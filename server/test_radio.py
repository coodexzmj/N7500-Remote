"""Software integration tests; no physical radio and no on-air transmission."""
import asyncio
import contextlib
import json
import math
from pathlib import Path
import struct
import tempfile
import time
import unittest
import wave
from aiohttp import ClientSession, CookieJar, WSMsgType
from aiohttp.test_utils import TestServer
from app import create_app, Radio, SERVER_VERSION, RX_TAIL_GUARD
from audio import SbcEncoder, SbcDecoder, Recorder, RATE, export_wav, recording_duration
from transcribe import Transcriber
import morse
from streaming import AudioSubscriber,VoiceEncoder
from protocol import gaia, GaiaParser, AudioParser, audio_data, status_dict, decode_channel, empty_channel, patch_channel_frequencies, channel_power, patch_channel_power, patch_channel_settings, patch_channel_sub_audios, patch_channel_name, patch_dual_watch, patch_selected_vfo, patch_channel_slot, patch_watch_channel, patch_squelch_level, patch_tail_elim, bss_settings_dict, patch_bss_settings, encode_sub_audio, sub_audio_json, settings_dict, patch_active_channel, UNSET, p, END


def settings_dict_without_squelch(raw):
    """settings_dict now carries squelch_level and tail_elim; legacy fixtures do not model them."""
    data = settings_dict(raw)
    data.pop('squelch_level', None)
    data.pop('tail_elim', None)
    return data


class CodecTests(unittest.TestCase):
    def test_voice_stream_is_quarter_pcm_bandwidth_and_decodes(self):
        pcm=struct.pack('<'+'h'*32000,*[round(8000*math.sin(2*math.pi*1000*n/RATE)) for n in range(32000)])
        encoder=VoiceEncoder()
        encoded=b''.join(encoder.encode(pcm[i:i+1280]) for i in range(0,len(pcm),1280))+encoder.finish()
        self.assertEqual(len(encoded),16000)
        self.assertEqual(len(pcm),4*len(encoded))
        decoded=[]
        for byte in encoded:
            u=(~byte)&255;t=(((u&15)<<3)+132)<<((u>>4)&7)
            decoded.append(132-t if u&128 else t-132)
        rms=math.sqrt(sum(x*x for x in decoded)/len(decoded))
        self.assertGreater(rms,3000);self.assertLess(rms,7000)

    def test_empty_channel_encoder_matches_n7500_defaults(self):
        for length in (25, 27):
            raw = empty_channel(3, length)
            channel = decode_channel(raw)
            self.assertEqual((len(raw), channel.channel_id), (length, 3))
            self.assertEqual((channel.rx_freq, channel.tx_freq, channel.name_str), (0, 0, ''))
            self.assertEqual(channel_power(channel), 'high')
            self.assertFalse(channel.bandwidth == p.BandwidthType.WIDE)
        with self.assertRaises(ValueError): empty_channel(-1)
        with self.assertRaises(ValueError): empty_channel(256)
        with self.assertRaises(ValueError): empty_channel(0, 26)

    def test_power_patch_only_changes_two_power_bits(self):
        original=bytearray(25)
        original[13]=0xbd
        original[15:25]='友好中继'.encode('gbk').ljust(10,b'\0')
        original=bytes(original)
        for level in ('low','medium','high'):
            updated=patch_channel_power(original,level)
            self.assertEqual(updated[:13]+updated[14:],original[:13]+original[14:])
            self.assertEqual(updated[13]&~0x42,original[13]&~0x42)
            self.assertEqual(channel_power(decode_channel(updated)),level)
        with self.assertRaises(ValueError):patch_channel_power(original,'turbo')

    def test_slot_and_vfo_patches_preserve_other_settings(self):
        original=bytearray(range(22))
        original[0]=0x4b;original[9]=0x02;original[1]=0xe5
        original=bytes(original)

        selected_a=patch_selected_vfo(original,'A')
        selected_b=patch_selected_vfo(original,'B')
        self.assertEqual(settings_dict_without_squelch(selected_a),dict(channel_a=4,channel_b=43,selected_vfo=1,dual_watch=True,scan=False))
        self.assertEqual(settings_dict_without_squelch(selected_b),dict(channel_a=4,channel_b=43,selected_vfo=2,dual_watch=True,scan=False))

        a_slot=patch_channel_slot(selected_a,'A',19)
        b_slot=patch_channel_slot(selected_b,'B',18)
        self.assertEqual(settings_dict_without_squelch(a_slot),dict(channel_a=19,channel_b=43,selected_vfo=1,dual_watch=True,scan=False))
        self.assertEqual(settings_dict_without_squelch(b_slot),dict(channel_a=4,channel_b=18,selected_vfo=2,dual_watch=True,scan=False))
        for updated in (selected_a,selected_b,a_slot,b_slot):
            self.assertEqual(updated[2:9]+updated[10:],original[2:9]+original[10:])

        active_a=patch_active_channel(original,19)
        watch_b=patch_watch_channel(original,18)
        self.assertEqual(settings_dict_without_squelch(active_a),dict(channel_a=19,channel_b=43,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual(settings_dict_without_squelch(watch_b),dict(channel_a=4,channel_b=18,selected_vfo=2,dual_watch=True,scan=False))
        with self.assertRaises(ValueError):patch_selected_vfo(original,'C')
        with self.assertRaises(ValueError):patch_channel_slot(original,'C',1)
        with self.assertRaises(ValueError):patch_channel_slot(original,'A',-1)

    def test_dual_watch_patch_keeps_selected_vfo_and_stops_scan(self):
        original=bytearray(range(22));original[0]=0x4b;original[9]=0x02;original[1]=0xe5;original=bytes(original)
        enabled=patch_dual_watch(original,True);disabled=patch_dual_watch(original,False)
        self.assertEqual(settings_dict_without_squelch(enabled),dict(channel_a=4,channel_b=43,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual(settings_dict_without_squelch(disabled),dict(channel_a=4,channel_b=43,selected_vfo=0,dual_watch=False,scan=False))
        for updated in (enabled,disabled):
            self.assertEqual(updated[2:9]+updated[10:],original[2:9]+original[10:])

        off=bytearray(range(22));off[0]=0x4b;off[9]=0x02;off[1]=0x80
        turned_on=patch_dual_watch(bytes(off),True)
        self.assertEqual(settings_dict_without_squelch(turned_on),dict(channel_a=4,channel_b=43,selected_vfo=1,dual_watch=True,scan=False))
        with self.assertRaises(ValueError):patch_dual_watch(bytes(9),True)

    def test_tail_elim_patch_flips_only_byte2_bit7(self):
        original=bytearray(range(22));original[0]=0x4b;original[9]=0x02;original[1]=0xe5;original[2]=0x35;original=bytes(original)
        enabled=patch_tail_elim(original,True)
        disabled=patch_tail_elim(enabled,False)
        self.assertTrue(settings_dict(enabled)['tail_elim'])
        self.assertFalse(settings_dict(disabled)['tail_elim'])
        self.assertEqual(enabled[2],0xb5)
        self.assertEqual(disabled[2],0x35)
        self.assertEqual(enabled[2],0x35|0x80)
        for updated in (enabled,disabled):
            self.assertEqual(updated[1],0x65,'scan bit must be cleared like other settings writes')
            self.assertEqual(updated[:1]+updated[3:],original[:1]+original[3:])
        with self.assertRaises(ValueError):patch_tail_elim(bytes(9),True)

    def test_bss_signaling_patch_flips_only_ptt_release_flags(self):
        # Actual block read from the N1 radio (50 bytes): ptt_release_send_id_info,
        # ptt_release_send_bss_user_id are on and the ID info string is AF77.
        raw=bytes.fromhex('0060001e0000000041463737')+bytes(38)
        before=bss_settings_dict(raw)
        self.assertTrue(before['ptt_release_send_id_info'])
        self.assertTrue(before['ptt_release_send_bss_user_id'])
        self.assertEqual(before['ptt_release_id_info'],'AF77')
        updated=patch_bss_settings(raw,{'ptt_release_send_id_info':False,'ptt_release_send_bss_user_id':False})
        after=bss_settings_dict(updated)
        self.assertFalse(after['ptt_release_send_id_info'])
        self.assertFalse(after['ptt_release_send_bss_user_id'])
        self.assertEqual(after['ptt_release_id_info'],'AF77')
        self.assertEqual(len(updated),len(raw))
        self.assertEqual(patch_bss_settings(raw,{}),raw)
        restored=patch_bss_settings(updated,{'ptt_release_send_id_info':True,'ptt_release_send_bss_user_id':True})
        self.assertEqual(restored,raw)
        renamed=patch_bss_settings(raw,{'ptt_release_id_info':'BG5XYZ'})
        self.assertEqual(bss_settings_dict(renamed)['ptt_release_id_info'],'BG5XYZ')
        self.assertEqual(bss_settings_dict(patch_bss_settings(renamed,{'ptt_release_id_info':''}))['ptt_release_id_info'],'')
        with self.assertRaises(ValueError):patch_bss_settings(raw,{'ptt_release_id_info':'1234567890123'})
        with self.assertRaises(ValueError):bss_settings_dict(bytes(49))
        with self.assertRaises(ValueError):patch_bss_settings(bytes(49),{'mic_e_en':True})

    def test_channel_name_patch_writes_gb18030_and_rejects_overlong_names(self):
        original=p.RfCh.from_bytes(bytes(25))
        original.rx_freq=original.tx_freq=438.5
        original.name_str='LOCAL'
        raw=original.to_bytes()
        named=patch_channel_name(raw,'中继A')
        cleared=patch_channel_name(named,None)
        self.assertEqual(named[:15]+named[25:],raw[:15]+raw[25:])
        self.assertEqual(decode_channel(named).name_str,'中继A')
        self.assertEqual(named[15:25],'中继A'.encode('gb18030').ljust(10,b'\0'))
        self.assertEqual(decode_channel(cleared).name_str,'')
        self.assertEqual(cleared[15:25],bytes(10))
        combined=patch_channel_settings(raw,439.125,431.125,name='中继')
        self.assertEqual(decode_channel(combined).name_str,'中继')
        for value in ('一二三四五六','12345678901'):
            with self.assertRaises(ValueError):patch_channel_name(raw,value)
        with self.assertRaises(ValueError):patch_channel_name(raw,123)
        with self.assertRaises(ValueError):patch_channel_name(bytes(24),'A')

    def test_legacy_chinese_channel_names_and_opaque_write(self):
        for encoding, name in [('gbk','友好中继'), ('utf-8','北京'), ('ascii','LOCAL')]:
            original=bytearray(25)
            original[13]=0x55
            original[14]=0xa0
            encoded=name.encode(encoding)
            original[15:25]=encoded.ljust(10,b'\x00')
            original=bytes(original)
            self.assertEqual(decode_channel(original).name_str,name)
            updated=patch_channel_frequencies(original,439.125,431.125)
            self.assertEqual(updated[:1]+updated[9:],original[:1]+original[9:])
            self.assertEqual(decode_channel(updated).rx_freq,439.125)
            self.assertEqual(decode_channel(updated).tx_freq,431.125)
            self.assertEqual(decode_channel(updated).name_str,name)

    def test_sub_audio_codec_and_json_values(self):
        self.assertIs(encode_sub_audio(UNSET),UNSET)
        self.assertIsNone(encode_sub_audio(None))
        self.assertIsNone(encode_sub_audio('   '))
        self.assertEqual(encode_sub_audio(88.5),88.5)
        self.assertEqual(encode_sub_audio('CTCSS88.5'),88.5)
        self.assertEqual(encode_sub_audio('t 88.5'),88.5)
        self.assertEqual(encode_sub_audio('DCS023'),p.DCS(23))
        self.assertEqual(encode_sub_audio('D023'),p.DCS(23))
        self.assertEqual(sub_audio_json(None),None)
        self.assertEqual(sub_audio_json(88.5),88.5)
        self.assertEqual(sub_audio_json(p.DCS(23)),'DCS023')
        for value in ('DCS000','DCS6700','CTCSS66.9','CTCSS254.2','hello',True):
            with self.assertRaises(ValueError):encode_sub_audio(value)

    def test_combined_channel_patch_preserves_unrelated_bytes_and_optional_fields(self):
        original=p.RfCh.from_bytes(bytes(25))
        original.tx_mod=p.ModulationType.AM
        original.rx_mod=p.ModulationType.AM
        original.tx_freq=431.125
        original.rx_freq=439.125
        original.tx_sub_audio=p.DCS(23)
        original.rx_sub_audio=88.5
        original.tx_at_max_power=True
        original.bandwidth=p.BandwidthType.WIDE
        original.name_str='LOCAL'
        raw=original.to_bytes()
        updated=patch_channel_settings(raw,145.5,145.5,power='low',
                                      rx_sub_audio='CTCSS103.5',tx_sub_audio='DCS754')
        decoded=decode_channel(updated)
        self.assertEqual((decoded.tx_freq,decoded.rx_freq),(145.5,145.5))
        self.assertEqual(channel_power(decoded),'low')
        self.assertEqual(sub_audio_json(decoded.rx_sub_audio),103.5)
        self.assertEqual(sub_audio_json(decoded.tx_sub_audio),'DCS754')
        self.assertEqual(decoded.name_str,'LOCAL')
        self.assertEqual(decoded.bandwidth,original.bandwidth)
        self.assertEqual(updated[:1]+updated[14:],raw[:1]+raw[14:])
        self.assertEqual(updated[1]&0xc0,raw[1]&0xc0)
        self.assertEqual(updated[5]&0xc0,raw[5]&0xc0)

        unchanged=patch_channel_settings(raw,438.5,438.5,power=UNSET)
        decoded=decode_channel(unchanged)
        self.assertEqual(channel_power(decoded),'high')
        self.assertEqual(sub_audio_json(decoded.rx_sub_audio),88.5)
        self.assertEqual(sub_audio_json(decoded.tx_sub_audio),'DCS023')

        cleared=patch_channel_sub_audios(raw,rx=None,tx=None)
        decoded=decode_channel(cleared)
        self.assertIsNone(decoded.rx_sub_audio)
        self.assertIsNone(decoded.tx_sub_audio)
        self.assertEqual(cleared[9:13],bytes(4))
        self.assertEqual(cleared[:9]+cleared[13:],raw[:9]+raw[13:])

    def test_unrecognized_name_bytes_do_not_break_status(self):
        raw=bytes(15)+b'\xff'*10
        self.assertIn('\ufffd',decode_channel(raw).name_str)
        self.assertEqual(patch_channel_frequencies(raw,145.5,145.5)[15:],raw[15:])

    def test_fragmented_gaia_and_resynchronization(self):
        wire=gaia(20,b'\x00\x80\x00',True)
        parser=GaiaParser(); result=[]
        for byte in b'noise'+wire+wire:
            result.extend(parser.feed(bytes([byte])))
        self.assertEqual(result,[(20,True,b'\x00\x80\x00')]*2)

    def test_audio_escape_and_fragmentation(self):
        payload=b'\x7e\x7d\x9c'+bytes(range(255))
        parser=AudioParser(); result=[]
        for byte in audio_data(payload)+END:
            result.extend(parser.feed(bytes([byte])))
        self.assertEqual(result,[b'\x00'+payload,b'\x01'+bytes(8)])

    def test_old_status_does_not_invent_rssi(self):
        status=status_dict(b'\x80\x00')
        self.assertIsNone(status['rssi_raw'])
        self.assertEqual(status['channel'],0)
        self.assertEqual(status_dict(b'\x80\x00\xf0\x00')['rssi_raw'],15)

    def test_sbc_roundtrip_and_radio_format(self):
        source=struct.pack('<'+'h'*6400,*[round(8000*math.sin(2*math.pi*1000*n/RATE)) for n in range(6400)])
        encoded=SbcEncoder().encode(source)
        self.assertEqual(encoded[0],0x9c)
        self.assertEqual(encoded[1],0x71) # 32k, 16 blocks, mono, 8 subbands
        self.assertEqual(encoded[2],16)
        decoder=SbcDecoder()
        decoded=b''.join(decoder.decode(encoded))+b''.join(decoder.finish())
        self.assertEqual(len(decoded),len(source))
        self.assertGreater(len(decoded),len(source)*.9)
        self.assertGreater(max(struct.unpack('<'+'h'*(len(decoded)//2),decoded)),2000)


    def test_transcriber_uses_offline_cache_without_reloading_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'20260101T000000-rx-01234567.wav'
            with wave.open(str(path),'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*32000)
            transcriber=Transcriber(tmp)
            calls=[]
            transcriber._recognize=lambda recording:calls.append(recording) or '测试语音'
            self.assertEqual(asyncio.run(transcriber.transcribe(path)),'测试语音')
            self.assertEqual(asyncio.run(transcriber.transcribe(path)),'测试语音')
            self.assertEqual(calls,[path])
            self.assertTrue(transcriber.cache_path(path).is_file())

    def test_transcriber_selects_vosk_model_root_not_acoustic_model_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'vosk-model-small-cn-0.22'
            (root/'am').mkdir(parents=True)
            (root/'graph').mkdir()
            (root/'am'/'final.mdl').write_bytes(b'acoustic')
            (root/'graph'/'Gr.fst').write_bytes(b'graph')
            wrapper=Path(tmp)/'vosk'
            wrapper.mkdir()
            (wrapper/'nested-model').symlink_to(root,target_is_directory=True)
            transcriber=Transcriber(tmp)
            self.assertEqual(transcriber.model_path(),root.resolve())

    def test_transcriber_prefers_sensevoice_model_and_rejects_old_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'sensevoice'/'sensevoice-model'
            root.mkdir(parents=True)
            (root/'model.int8.onnx').write_bytes(b'model')
            (root/'tokens.txt').write_text('tokens',encoding='utf-8')
            transcriber=Transcriber(tmp)
            self.assertEqual(transcriber.sensevoice_model_path(),root.resolve())
            self.assertEqual(transcriber.engine_name(),'sensevoice')
            path=Path(tmp)/'20260101T000000-rx-01234567.wav'
            path.write_bytes(b'wav')
            cache=transcriber.cache_path(path)
            cache.write_text(json.dumps({'text':'旧缓存'},ensure_ascii=False),encoding='utf-8')
            self.assertIsNone(transcriber._read_cache(path))
            self.assertFalse(cache.exists())

    def test_recorder_stores_opus_and_exports_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder=Recorder(tmp,quota_bytes=10**9)
            pcm=bytes(RATE*2*2)
            recorder.write('rx',pcm); recorder.close()
            item=recorder.files()[0]
            self.assertTrue(item['name'].endswith('.ogg'),'recordings are stored as Ogg/Opus')
            path=Path(tmp)/item['name']
            self.assertAlmostEqual(item['duration_seconds'],2.0,delta=.06)
            self.assertLess(path.stat().st_size,len(pcm)//8,'Opus must be far smaller than the PCM it stores')
            exported=export_wav(path,Path(tmp)/'exports')
            try:
                with wave.open(str(exported),'rb') as wav:
                    self.assertEqual((wav.getnchannels(),wav.getsampwidth(),wav.getframerate()),(1,2,RATE))
                    self.assertAlmostEqual(wav.getnframes()/RATE,2.0,delta=.06)
            finally:
                exported.unlink(missing_ok=True)
            self.assertAlmostEqual(recording_duration(path),2.0,delta=.06)

    def test_recorder_keeps_only_the_newest_recordings(self):
        with tempfile.TemporaryDirectory() as tmp:
            names=[]
            for index in range(5):
                name='2026010%dT000000-rx-0000000%d.wav'%(index,index)
                path=Path(tmp)/name
                with wave.open(str(path),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*32000)
                path.with_suffix(path.suffix+'.json').write_text(
                    json.dumps({'side':'A','channel_id':0,'channel_name':'测试'},ensure_ascii=False),encoding='utf-8')
                names.append(name)
            Recorder(tmp,max_files=3,quota_bytes=10**9)
            self.assertEqual(sorted(p.name for p in Path(tmp).glob('*.wav')),names[2:])
            self.assertEqual(len(list(Path(tmp).glob('*.json'))),3,'sidecar metadata of pruned files must go too')

    def test_recorder_prunes_by_bytes_as_well_as_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(4):
                path=Path(tmp)/('2026010%dT000000-rx-0000000%d.wav'%(index,index))
                with wave.open(str(path),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*64000)
            Recorder(tmp,max_files=100,quota_bytes=100000)
            remaining=list(Path(tmp).glob('*.wav'))
            self.assertEqual(len(remaining),1,'only the newest file fits the byte quota')

    def test_recorder_list_is_cached_and_invalidated_on_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder=Recorder(tmp)
            recorder.write('rx',bytes(RATE*4));recorder.close()
            first=recorder.files()
            self.assertEqual(len(first),1)
            self.assertIs(first,recorder.files(),'the list must be served from cache within a second')
            recorder.write('rx',bytes(RATE*4));recorder.close()
            second=recorder.files()
            self.assertEqual(len(second),2,'closing a recording must invalidate the cached list')
            self.assertIsNot(first,second)

    def test_recorder_protects_long_recordings_and_deletes_manually(self):
        with tempfile.TemporaryDirectory() as tmp:
            def make(name, seconds):
                path=Path(tmp)/name
                with wave.open(str(path),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*(RATE*2*seconds))
                path.with_suffix(path.suffix+'.json').write_text(json.dumps({'side':'A','channel_id':0,'channel_name':'测试'}),encoding='utf-8')
                return path
            long_file=make('20260101T000001-rx-00000001.wav',31)
            old_short=make('20260101T000002-rx-00000002.wav',1)
            new_short=make('20260101T000003-rx-00000003.wav',1)
            recorder=Recorder(tmp,max_files=2,quota_bytes=10**9)
            self.assertTrue(long_file.exists(),'long recordings must survive automatic pruning')
            self.assertFalse(old_short.exists(),'short recordings are still pruned when over the limit')
            self.assertTrue(new_short.exists())
            self.assertFalse(old_short.with_suffix(old_short.suffix+'.json').exists())
            items={item['name']:item for item in recorder.files()}
            self.assertTrue(items[long_file.name]['protected'])
            self.assertFalse(items[new_short.name]['protected'])
            recorder.delete(long_file.name)
            self.assertFalse(long_file.exists())
            self.assertFalse(long_file.with_suffix(long_file.suffix+'.json').exists())
            self.assertNotIn(long_file.name,{item['name'] for item in Recorder(tmp,max_files=10,quota_bytes=10**9).files()})

    def test_recorder_manual_keep_protects_short_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            def make(name, seconds=1):
                path=Path(tmp)/name
                with wave.open(str(path),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*(RATE*2*seconds))
                path.with_suffix(path.suffix+'.json').write_text(json.dumps({'side':'A','channel_id':0,'channel_name':'测试'}),encoding='utf-8')
                return path
            saved=make('20260101T000001-rx-00000001.wav')
            newer=make('20260101T000002-rx-00000002.wav')
            recorder=Recorder(tmp,max_files=10,quota_bytes=10**9)
            recorder.set_kept(saved.name,True)
            self.assertTrue((Path(tmp)/(saved.name+'.keep')).is_file())
            items={item['name']:item for item in recorder.files()}
            self.assertTrue(items[saved.name]['kept'])
            self.assertTrue(items[saved.name]['protected'])
            self.assertFalse(items[newer.name]['kept'])
            Recorder(tmp,max_files=1,quota_bytes=10**9)
            self.assertTrue(saved.exists(),'manually saved short recordings survive automatic pruning')
            self.assertFalse(newer.exists(),'unsaved older-limit recordings are still pruned')
            recorder=Recorder(tmp,max_files=10,quota_bytes=10**9)
            recorder.set_kept(saved.name,False)
            self.assertFalse(recorder.is_kept(saved.name))
            self.assertFalse(recorder.is_protected(saved.name))
            recorder.set_kept(saved.name,True)
            recorder.delete(saved.name)
            self.assertFalse(saved.exists())
            self.assertFalse((Path(tmp)/(saved.name+'.keep')).exists(),'deleting a recording removes its keep marker')

    def test_recorder_defers_prune_and_announces_closed_recordings(self):
        with tempfile.TemporaryDirectory() as tmp:
            def make(name):
                path=Path(tmp)/name
                with wave.open(str(path),'wb') as wav:
                    wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*32000)
                return path
            old=make('20260101T000001-rx-00000001.wav')
            new=make('20260101T000002-rx-00000002.wav')
            recorder=Recorder(tmp,max_files=2,quota_bytes=10**9)
            self.assertEqual(len(list(Path(tmp).glob('*.wav'))),2)
            recorder.write('rx',bytes(RATE*2))
            self.assertTrue(recorder.prune_requested(),'write must not prune on the audio path')
            self.assertEqual(recorder.take_closed(),[])
            self.assertEqual(len(list(Path(tmp).glob('*.ogg')))+len(list(Path(tmp).glob('*.wav'))),3)
            recorder.close()
            closed=recorder.take_closed()
            self.assertEqual(len(closed),1)
            self.assertTrue(closed[0].endswith('.ogg'))
            self.assertEqual(recorder.take_closed(),[])
            recorder.prune()
            self.assertFalse(recorder.prune_requested())
            self.assertFalse(old.exists(),'background prune still enforces the count limit')
            self.assertTrue(new.exists())
            self.assertTrue((Path(tmp)/closed[0]).exists())

    def test_recorder_kept_cache_tracks_set_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'20260101T000001-rx-00000001.wav'
            with wave.open(str(path),'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*64000)
            recorder=Recorder(tmp,quota_bytes=10**9)
            self.assertFalse(recorder.files()[0]['kept'])
            recorder.set_kept(path.name,True)
            self.assertTrue(recorder.files()[0]['kept'])
            recorder.set_kept(path.name,False)
            self.assertFalse(recorder.files()[0]['kept'])

    def test_analysis_process_runs_tail_and_pcm_jobs_out_of_process(self):
        from analysis_process import AnalysisProcess
        with tempfile.TemporaryDirectory() as tmp:
            recorder=Recorder(tmp,quota_bytes=10**9)
            recorder.write('rx',bytes(RATE*2*2));recorder.close()
            path=Path(tmp)/recorder.files()[0]['name']
            worker=AnalysisProcess()
            try:
                report=worker.analyze_tail(path)
                self.assertIn('detected',report)
                self.assertFalse(report['detected'])
                self.assertEqual(worker.analyze_pcm(bytes(32000*2),{'side':'A'},RATE),[])
                self.assertTrue(worker._proc is not None and worker._proc.poll() is None,
                                'one persistent child process serves repeated jobs')
            finally:
                worker.close()
            self.assertIsNone(worker._proc)

    def test_recorder_source_metadata_and_source_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder=Recorder(tmp)
            recorder.write('rx',bytes(RATE*4),dict(side='A',channel_id=2,channel_name='中继A'))
            recorder.write('rx',bytes(RATE*4),dict(side='B',channel_id=3,channel_name='中继B'))
            recorder.close()
            files=recorder.files()
            self.assertEqual([file['source'] for file in sorted(files,key=lambda file:file['source']['side'])],[
                dict(side='A',channel_id=2,channel_name='中继A'),
                dict(side='B',channel_id=3,channel_name='中继B')])
            for file in files:
                metadata=Path(tmp)/file['name']
                self.assertTrue(Path(str(metadata)+'.json').is_file())


class TokenValidationTests(unittest.TestCase):
    def test_token_length_boundaries_and_shared_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            for length in (6, 32):
                with self.subTest(length=length):
                    create_app(tmp, 'g'*length, 'c'*length, True, False)
            create_app(tmp, 'abc123', 'abc123', True, False)
            for length in (5, 33):
                with self.subTest(length=length):
                    with self.assertRaises(ValueError):
                        create_app(tmp, 'g'*length, 'c'*length, True, False)

class FakeTailscale:
    """Deterministic manager double; never starts a real tunnel or login."""

    def __init__(self):
        self.online = False
        self.serve_enabled = False
        self.login_calls = 0
        self.serve_calls = 0
        self.close_calls = 0
        self.login_url = 'https://example.invalid/tailscale-test-login'

    async def status(self, force=False):
        return {
            'installed': True,
            'running': True,
            'backend_state': 'Running' if self.online else 'NeedsLogin',
            'state_label': '已连接' if self.online else '等待登录',
            'online': self.online,
            'hostname': 'n7500-n1',
            'dns_name': 'n7500-n1.example.ts.net' if self.online else '',
            'ips': ['100.64.0.1'] if self.online else [],
            'login_url': '' if self.online else self.login_url,
            'serve_enabled': self.serve_enabled,
            'serve_url': 'https://n7500-n1.example.ts.net' if self.serve_enabled else '',
            'error': '',
            'login_pending': False,
        }

    async def start_login(self):
        self.login_calls += 1
        return await self.status(force=True)

    async def ensure_serve(self, force=False):
        self.serve_calls += 1
        self.online = True
        self.serve_enabled = True
        return await self.status(force=True)

    async def close(self):
        self.close_calls += 1


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env_path=Path(self.tmp.name)/'.env'
        self.env_path.write_text(
            'PORT=8081\n'
            'GATEWAY_TOKEN=' + 'g'*32 + '\n'
            'CONTROL_TOKEN=' + 'c'*32 + '\n'
            'TX_ENABLED=false\n'
            'SECURE_COOKIE=false\n'
            'LAN_URL=http://127.0.0.1:8081\n'
            'DATA_DIR=' + self.tmp.name + '\n',
            encoding='utf-8', newline='\n')
        self.ts=FakeTailscale()
        self.app=create_app(self.tmp.name,'g'*32,'c'*32,True,False,
                            env_file=self.env_path, tailscale_manager=self.ts,
                            lan_url='http://127.0.0.1:8081')
        self.server=TestServer(self.app)
        await self.server.start_server()
        self.client=ClientSession(cookie_jar=CookieJar(unsafe=True))
        self.origin=str(self.server.make_url('/')).rstrip('/')
        self.headers={'Origin':self.origin}
        self.gateway=None;self.simulator=None
        self.channel=p.RfCh.from_bytes(bytes(25))
        self.channel.rx_freq=self.channel.tx_freq=438.5
        self.settings=bytearray(22)
        self.received=[]
        self.reply_delay=0
        self.forced_status=None
        self.monitor_locked=False
        self.disabled_channels=set()
        self.local_tx=False
        self.channel_writes=0

    async def asyncTearDown(self):
        if self.gateway:
            await self.gateway.close()
        if self.simulator:
            self.simulator.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.simulator
        await self.client.close()
        await self.server.close()
        self.tmp.cleanup()

    async def login(self):
        r=await self.client.post(self.server.make_url('/login'),headers=self.headers,json={'token':'c'*32})
        self.assertEqual(r.status,200)

    async def receive(self,ws,kind):
        for _ in range(40):
            msg=await asyncio.wait_for(ws.receive(),3)
            if msg.type==WSMsgType.TEXT:
                data=json.loads(msg.data)
                if data.get('type')==kind:
                    return data
        self.fail(f'No {kind} message')

    async def fake_gateway(self):
        self.gateway=await self.client.ws_connect(self.server.make_url('/gateway'),headers={'Authorization':'Bearer '+'g'*32})
        async def simulate():
            parser=GaiaParser()
            async for msg in self.gateway:
                if msg.type==WSMsgType.TEXT:
                    data=json.loads(msg.data);self.received.append(data['type'])
                    if data['type']=='arm':
                        await self.gateway.send_json({'type':'armed'})
                elif msg.type==WSMsgType.BINARY:
                    if msg.data[0]==2:
                        self.received.append(msg.data)
                    if msg.data[0]!=1:
                        continue
                    for command,_,body in parser.feed(msg.data[1:]):
                        if command==6:continue
                        if command==4:
                            info=p.DevInfo.from_bytes(bytes(10));info.product_id=1;info.channel_count=1
                            reply=info.to_bytes()
                        elif command==20:
                            settings=settings_dict_without_squelch(bytes(self.settings))
                            active=settings['channel_b'] if settings['selected_vfo']==2 else settings['channel_a']
                            if self.forced_status is not None:
                                active=self.forced_status
                            status=p.StatusExt.from_bytes(b'\x80\x00\x80\x00')
                            status.curr_ch_id_lower=active & 15
                            status.curr_channel_id_upper=active >> 4
                            status.is_in_tx=self.local_tx
                            reply=status.to_bytes()
                        elif command==13:
                            channel=p.RfCh.from_bytes(self.channel.to_bytes())
                            channel.channel_id=body[0]
                            channel.tx_disable=body[0] in self.disabled_channels
                            reply=channel.to_bytes()
                        elif command==14:
                            self.channel=p.RfCh.from_bytes(body);self.channel_writes+=1;reply=bytes([self.channel.channel_id])
                        elif command==10:
                            reply=bytes(self.settings)
                        elif command==11:
                            self.settings[:]=body
                            if not self.monitor_locked:self.forced_status=None
                            reply=b''
                        else:
                            raise AssertionError(f'Unexpected command {command}')
                        packet=bytes([1])+gaia(command,b'\x00'+reply,True)
                        if self.reply_delay:
                            await asyncio.sleep(self.reply_delay)
                        # Android chunks RFCOMM independently of GAIA frames.
                        await self.gateway.send_bytes(packet[:6])
                        await self.gateway.send_bytes(bytes([1])+packet[6:])
        self.simulator=asyncio.create_task(simulate())
        await self.gateway.send_json({'type':'ready','protocol':1})
        for _ in range(60):
            if self.app['radio'].ready:return
            await asyncio.sleep(.025)
        self.fail('Radio did not initialize')

    async def control(self):
        return await self.client.ws_connect(self.server.make_url('/control'),headers=self.headers)

    async def audio_client(self,format='pcm'):
        ws=await self.client.ws_connect(self.server.make_url('/audio?format='+format),headers=self.headers)
        meta=await ws.receive_json(timeout=3)
        self.assertEqual(meta['type'],'audio_format')
        self.assertEqual(meta['codec'],'pcm' if format=='pcm' else 'mulaw')
        return ws

    async def test_auth_and_origin_and_private_recordings(self):
        self.assertEqual((await self.client.get(self.server.make_url('/recordings'))).status,401)
        self.assertEqual((await self.client.post(self.server.make_url('/login'),json={'token':'c'*32})).status,403)
        self.assertEqual((await self.client.post(self.server.make_url('/login'),headers=self.headers,json={'token':'wrong'})).status,401)
        self.assertEqual((await self.client.get(self.server.make_url('/gateway'))).status,401)
        await self.login()
        self.assertEqual((await self.client.get(self.server.make_url('/recordings'))).status,200)
        response=await self.client.get(self.server.make_url('/recordings/not-a-recording.wav'))
        self.assertEqual(response.status,404)


    async def test_recording_transcription_requires_auth_and_valid_file(self):
        endpoint=self.server.make_url('/recordings/20260101T000000-rx-01234567.wav/transcribe')
        self.assertEqual((await self.client.post(endpoint,headers=self.headers,json={})).status,401)
        await self.login()
        self.assertEqual((await self.client.post(self.server.make_url('/recordings/not-a-recording.wav/transcribe'),headers=self.headers,json={})).status,404)
        radio=self.app['radio']
        recording=Path(self.tmp.name)/'recordings'/'20260101T000000-rx-01234567.wav'
        recording.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(recording),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*32000)
        class FakeTranscriber:
            def __init__(self):self.calls=[]
            async def transcribe(self,path):self.calls.append(Path(path));return '测试语音'
        radio.transcriber=FakeTranscriber()
        response=await self.client.post(endpoint,headers=self.headers,json={})
        self.assertEqual(response.status,200)
        data=await response.json()
        self.assertEqual((data['name'],data['text']),('20260101T000000-rx-01234567.wav','测试语音'))
        self.assertEqual(radio.transcriber.calls,[recording])
        self.assertEqual((await self.client.post(endpoint,headers={'Origin':'https://example.invalid'},json={})).status,403)

    async def test_recording_keep_endpoint_saves_and_releases_short_recording(self):
        name='20260101T000001-rx-01234567.wav'
        url=self.server.make_url('/recordings/'+name+'/keep')
        self.assertEqual((await self.client.post(url,headers={'Origin':self.origin},json={'kept':True})).status,401)
        await self.login()
        self.assertEqual((await self.client.post(self.server.make_url('/recordings/not-a-recording.wav/keep'),headers=self.headers,json={'kept':True})).status,404)
        recording=Path(self.tmp.name)/'recordings'/name
        recording.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(recording),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*(RATE*2*2))
        bad_origin=await self.client.post(url,headers={'Origin':'https://example.invalid'},json={'kept':True})
        self.assertEqual(bad_origin.status,403)
        response=await self.client.post(url,headers=self.headers,json={'kept':True})
        self.assertEqual(response.status,200)
        data=await response.json()
        self.assertEqual((data['ok'],data['kept'],data['protected']),(True,True,True))
        files=await (await self.client.get(self.server.make_url('/recordings'))).json()
        item=next(file for file in files if file['name']==name)
        self.assertEqual((item['kept'],item['protected']),(True,True))
        response=await self.client.post(url,headers=self.headers,json={'kept':False})
        self.assertEqual((await response.json())['protected'],False)
        files=await (await self.client.get(self.server.make_url('/recordings'))).json()
        item=next(file for file in files if file['name']==name)
        self.assertEqual((item['kept'],item['protected']),(False,False))

    async def test_recording_signal_and_delete_endpoints(self):
        name='20260101T000000-rx-01234567.wav'
        signal_url=self.server.make_url('/recordings/'+name+'/signal')
        delete_url=self.server.make_url('/recordings/'+name)
        self.assertEqual((await self.client.get(signal_url)).status,401)
        await self.login()
        self.assertEqual((await self.client.get(self.server.make_url('/recordings/not-a-recording.wav/signal'))).status,404)
        recording=Path(self.tmp.name)/'recordings'/name
        recording.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(recording),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(b'\0'*(RATE*2))
        response=await self.client.get(signal_url)
        self.assertEqual(response.status,200)
        data=await response.json()
        self.assertEqual(data['name'],name)
        self.assertIn('detected',data)
        self.assertIn('summary',data)
        self.assertEqual(data['events'],[])
        self.assertEqual((await self.client.delete(delete_url,headers={'Origin':'https://example.invalid'})).status,403)
        self.assertEqual((await self.client.delete(self.server.make_url('/recordings/not-a-recording.wav'),headers=self.headers)).status,404)
        response=await self.client.delete(delete_url,headers=self.headers)
        self.assertEqual(response.status,200)
        self.assertTrue((await response.json())['ok'])
        self.assertFalse(recording.exists())
        self.assertEqual((await self.client.get(signal_url)).status,404)


    async def test_morse_transmit_endpoint_is_removed(self):
        await self.login()
        endpoint=self.server.make_url('/api/morse')
        self.assertEqual((await self.client.post(endpoint,headers=self.headers,json={'text':'SOS'})).status,404)

    async def test_control_token_is_customizable_persisted_and_keeps_current_session(self):
        await self.login()
        endpoint = self.server.make_url('/api/settings/control-token')
        response = await self.client.post(
            endpoint, headers=self.headers, json={'token': 'abc123', 'confirm': False})
        self.assertEqual(response.status, 400)
        for bad_token in ('short', 'x'*33, 'abc 12'):
            response = await self.client.post(
                endpoint, headers=self.headers, json={'token': bad_token, 'confirm': True})
            self.assertEqual(response.status, 400)

        response = await self.client.post(
            endpoint, headers=self.headers, json={'token': 'abc123', 'confirm': True})
        self.assertEqual(response.status, 200)
        raw = await response.text()
        data = json.loads(raw)
        self.assertTrue(data['ok'])
        self.assertTrue(data['changed'])
        self.assertEqual(data['length'], 6)
        self.assertNotIn('abc123', raw)

        env = self.env_path.read_text(encoding='utf-8')
        self.assertIn('CONTROL_TOKEN=abc123\n', env)
        self.assertIn('GATEWAY_TOKEN=' + 'g'*32 + '\n', env)
        self.assertEqual((await self.client.get(self.server.make_url('/api/system'))).status, 200)

        async with ClientSession() as other:
            old_response = await other.post(
                self.server.make_url('/login'), headers=self.headers, json={'token': 'c'*32})
            new_response = await other.post(
                self.server.make_url('/login'), headers=self.headers, json={'token': 'abc123'})
        self.assertEqual(old_response.status, 401)
        self.assertEqual(new_response.status, 200)

    async def test_control_token_change_requires_login_and_matching_origin(self):
        endpoint = self.server.make_url('/api/settings/control-token')
        payload = {'token': 'abc123', 'confirm': True}
        response = await self.client.post(endpoint, headers=self.headers, json=payload)
        self.assertEqual(response.status, 401)

        await self.login()
        response = await self.client.post(endpoint, json=payload)
        self.assertEqual(response.status, 403)
        response = await self.client.post(
            endpoint, headers={'Origin': 'https://example.invalid'}, json=payload)
        self.assertEqual(response.status, 403)

        response = await self.client.post(endpoint, headers=self.headers, json=payload)
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['changed'])
        self.assertEqual(data['length'], 6)
        self.assertEqual(self.env_path.read_text(encoding='utf-8').count('CONTROL_TOKEN=abc123\n'), 1)

    async def test_control_token_accepts_32_character_maximum(self):
        await self.login()
        token = 'z' * 32
        response = await self.client.post(
            self.server.make_url('/api/settings/control-token'),
            headers=self.headers, json={'token': token, 'confirm': True})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['changed'])
        self.assertEqual(data['length'], 32)
        self.assertIn('CONTROL_TOKEN=' + token + '\n',
                      self.env_path.read_text(encoding='utf-8'))

        async with ClientSession() as other:
            login = await other.post(
                self.server.make_url('/login'), headers=self.headers, json={'token': token})
        self.assertEqual(login.status, 200)

    async def test_audio_auth_format_and_control_ping(self):
        self.assertEqual((await self.client.get(self.server.make_url('/audio'),headers=self.headers)).status,401)
        await self.login()
        self.assertEqual((await self.client.get(self.server.make_url('/audio'))).status,403)
        self.assertEqual((await self.client.get(self.server.make_url('/audio?format=bad'),headers=self.headers)).status,400)
        ws=await self.control()
        await ws.send_json(dict(type='ping',sent=123.25))
        self.assertEqual((await self.receive(ws,'pong'))['sent'],123.25)
        await ws.close()

    async def test_radio_initialization_tuning_backup_and_readback(self):
        await self.login();await self.fake_gateway()
        ws=await self.control()
        state=await self.receive(ws,'status')
        self.assertTrue(state['ready']);self.assertEqual(state['radio']['rssi_raw'],8)
        await ws.send_json({'type':'tune','channel':0,'rx':439.125,'tx':431.125})
        result=await self.receive(ws,'ok')
        self.assertIn('读回',result['message'])
        self.assertEqual(self.channel.rx_freq,439.125)
        self.assertEqual(self.channel.tx_freq,431.125)
        backup=list((Path(self.tmp.name)/'backups').glob('*-ch0.json'))
        self.assertEqual(len(backup),1)
        prior=p.RfCh.from_bytes(bytes.fromhex(json.loads(backup[0].read_text())['payload_hex']))
        self.assertEqual(prior.rx_freq,438.5)
        await ws.send_json({'type':'select','channel':0})
        self.assertIn('切换', (await self.receive(ws,'ok'))['message'])
        await ws.send_json({'type':'tune','channel':0,'rx':99,'tx':431.125})
        self.assertIn('频率', (await self.receive(ws,'error'))['message'])
        await ws.close()

    async def test_tune_switches_the_transmitting_slot_and_keeps_the_region(self):
        await self.login();await self.fake_gateway()
        base=bytes(22)
        base=patch_channel_slot(base,'A',0)
        base=patch_channel_slot(base,'B',1)
        base=patch_dual_watch(base,True)
        base=patch_selected_vfo(base,'B')
        self.settings[:]=base
        self.app['radio'].info['channel_count']=4
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'tune','channel':2,'rx':439.5,'tx':439.5,'region':'家里'})
        self.assertIn('读回',(await self.receive(ws,'ok'))['message'])
        now=settings_dict_without_squelch(bytes(self.settings))
        self.assertEqual(now['channel_b'],2,'dual watch with B selected must switch B, not A')
        self.assertEqual(now['channel_a'],0,'the other slot must stay untouched')
        self.assertEqual(now['selected_vfo'],2,'the transmit VFO must not move')
        self.assertEqual(self.app['radio'].regions.get('2'),'家里')
        snapshot=self.app['radio'].snapshot()
        self.assertEqual(snapshot['regions'].get('2'),'家里','the snapshot must expose regions at the root for the page')
        await ws.send_json({'type':'region','channel':0,'region':'公司'})
        await self.receive(ws,'ok')
        self.assertEqual(self.app['radio'].regions.get('0'),'公司')
        stored=json.loads((Path(self.tmp.name)/'channel_regions.json').read_text(encoding='utf-8'))
        self.assertEqual(stored.get('0'),'公司','regions must survive a restart')
        await ws.close()

    async def test_switch_focus_and_tune_activate_requested_channel(self):
        await self.login();await self.fake_gateway()
        self.app['radio'].info['channel_count']=32
        self.settings[0]=0x47
        self.settings[1]=0xa5 # A=4, B=7 selected, scan on
        ws=await self.control()
        await ws.send_json({'type':'select','channel':19})
        self.assertIn('切换',(await self.receive(ws,'ok'))['message'])
        self.assertEqual(self.app['radio'].status['channel'],19)
        self.assertEqual(settings_dict(self.settings)['channel_b'],7)
        self.assertEqual(settings_dict(self.settings)['selected_vfo'],1)
        self.assertFalse(settings_dict(self.settings)['scan'])
        await ws.send_json({'type':'tune','channel':3,'rx':145.125,'tx':145.125})
        self.assertIn('切换',(await self.receive(ws,'ok'))['message'])
        self.assertEqual(self.app['radio'].status['channel'],3)
        self.assertEqual(self.app['radio'].last_operation['state'],'done')
        await ws.close()
        reconnected=await self.control()
        restored=await self.receive(reconnected,'status')
        self.assertEqual(restored['operation']['channel'],3)
        self.assertEqual(restored['operation']['state'],'done')
        await reconnected.close()

    async def test_control_reconnect_recovers_finished_switch_result(self):
        await self.login();await self.fake_gateway()
        self.app['radio'].info['channel_count']=32
        self.reply_delay=.03
        ws=await self.control()
        await ws.send_json({'type':'select','channel':2})
        for _ in range(10):
            status=await self.receive(ws,'status')
            if status.get('operation',{}).get('state')=='running':break
        await ws.close()
        for _ in range(100):
            if self.app['radio'].last_operation.get('state')=='done':break
            await asyncio.sleep(.02)
        self.assertEqual(self.app['radio'].status['channel'],2)
        reconnected=await self.control()
        status=await self.receive(reconnected,'status')
        self.assertEqual(status['operation']['state'],'done')
        self.assertIn('第 3 信道',status['operation']['message'])
        await reconnected.close()

    async def test_aprs_monitor_does_not_replace_main_voice_channel(self):
        self.forced_status=4
        await self.fake_gateway()
        self.assertEqual(self.app['radio'].status['channel'],4)
        self.assertEqual(self.app['radio'].snapshot()['active_channel'],0)
        self.assertEqual(self.forced_status,4)
        self.assertEqual(self.channel.rx_freq,438.5)

    async def test_switch_and_ptt_use_main_channel_during_aprs_monitor(self):
        self.forced_status=4;self.monitor_locked=True;self.disabled_channels={0}
        await self.login();await self.fake_gateway()
        self.app['radio'].info['channel_count']=32
        ws=await self.control()
        await ws.send_json({'type':'ptt_start'})
        self.assertIn('禁用发射',(await self.receive(ws,'error'))['message'])
        self.assertNotIn('arm',self.received)
        await ws.send_json({'type':'select','channel':2})
        self.assertIn('切换',(await self.receive(ws,'ok'))['message'])
        self.assertEqual(self.app['radio'].snapshot()['active_channel'],2)
        self.assertEqual(self.app['radio'].status['channel'],4)
        await ws.close()

    async def test_combined_tune_writes_frequency_power_and_sub_audio_once(self):
        self.channel.tx_sub_audio=p.DCS(23)
        self.channel.rx_sub_audio=88.5
        self.channel.tx_at_max_power=True
        await self.login();await self.fake_gateway()
        ws=await self.control()
        await ws.send_json(dict(type='tune',channel=0,rx=439.125,tx=431.125,
                                power='low',rx_sub_audio='CTCSS103.5',tx_sub_audio='DCS754'))
        result=await self.receive(ws,'ok')
        self.assertIn('频率、名称、功率与亚音',result['message'])
        self.assertEqual((self.channel.rx_freq,self.channel.tx_freq),(439.125,431.125))
        self.assertEqual(channel_power(self.channel),'low')
        self.assertEqual(sub_audio_json(self.channel.rx_sub_audio),103.5)
        self.assertEqual(sub_audio_json(self.channel.tx_sub_audio),'DCS754')
        self.assertEqual(self.channel_writes,1)
        self.assertEqual(len(list((Path(self.tmp.name)/'backups').glob('*-ch0.json'))),1)
        snap=self.app['radio'].channels[0]
        self.assertEqual(snap['rx_sub_audio'],103.5)
        self.assertEqual(snap['tx_sub_audio'],'DCS754')
        self.assertIn('frequency_locked',snap)
        await ws.close()

    async def test_combined_tune_keeps_omitted_power_and_clears_null_sub_audio(self):
        self.channel.tx_at_max_power=True
        self.channel.rx_sub_audio=p.DCS(23)
        self.channel.tx_sub_audio=88.5
        self.channel.fixed_tx_power=True
        await self.login();await self.fake_gateway()
        ws=await self.control()
        await ws.send_json(dict(type='tune',channel=0,rx=438.75,tx=438.75,
                                rx_sub_audio=None,tx_sub_audio=''))
        result=await self.receive(ws,'ok')
        self.assertIn('频率、名称、功率与亚音',result['message'])
        self.assertEqual(channel_power(self.channel),'high')
        self.assertIsNone(self.channel.rx_sub_audio)
        self.assertIsNone(self.channel.tx_sub_audio)
        self.assertEqual(self.channel_writes,1)
        await ws.send_json(dict(type='tune',channel=0,rx=438.75,tx=438.75,power='high'))
        self.assertIn('功率已锁定',(await self.receive(ws,'error'))['message'])
        self.assertEqual(self.channel_writes,1)
        await ws.close()

    async def test_combined_tune_capability_locks_and_transmission_guards(self):
        await self.login();await self.fake_gateway()
        ws=await self.control()
        await ws.send_json(dict(type='tune',channel=0,rx=438.75,tx=438.75,power='medium'))
        self.assertIn('未回报中功率',(await self.receive(ws,'error'))['message'])
        self.assertEqual(self.channel_writes,0)
        self.app['radio'].info['support_medium_power']=True
        await ws.send_json(dict(type='tune',channel=0,rx=438.75,tx=438.75,
                                power='medium',rx_sub_audio='DCS023'))
        self.assertIn('读回验证通过',(await self.receive(ws,'ok'))['message'])
        self.assertEqual(channel_power(self.channel),'medium')

        self.channel.fixed_freq=True
        writes=self.channel_writes
        await ws.send_json(dict(type='tune',channel=0,rx=439.0,tx=431.0))
        self.assertIn('频率已锁定',(await self.receive(ws,'error'))['message'])
        self.assertEqual(self.channel_writes,writes)
        self.channel.fixed_freq=False

        self.local_tx=True
        await ws.send_json(dict(type='tune',channel=0,rx=439.0,tx=431.0))
        self.assertIn('正在发射',(await self.receive(ws,'error'))['message'])
        self.assertEqual(self.channel_writes,writes)
        self.local_tx=False

        self.app['radio'].owner=object()
        await ws.send_json(dict(type='tune',channel=0,rx=439.0,tx=431.0))
        self.assertIn('结束发射',(await self.receive(ws,'error'))['message'])
        self.app['radio'].owner=None
        self.assertEqual(self.channel_writes,writes)
        await ws.close()

    async def test_power_write_readback_and_capability(self):
        await self.login();await self.fake_gateway()
        ws=await self.control()
        await ws.send_json(dict(type='power',channel=0,level='high'))
        self.assertIn('高功率',(await self.receive(ws,'ok'))['message'])
        self.assertTrue(self.channel.tx_at_max_power)
        self.assertFalse(self.channel.tx_at_med_power)
        await ws.send_json(dict(type='power',channel=0,level='medium'))
        self.assertIn('未回报',(await self.receive(ws,'error'))['message'])
        self.app['radio'].info['support_medium_power']=True
        await ws.send_json(dict(type='power',channel=0,level='medium'))
        self.assertIn('中功率',(await self.receive(ws,'ok'))['message'])
        self.assertTrue(self.channel.tx_at_med_power)
        await ws.send_json(dict(type='power',channel=0,level='low'))
        self.assertIn('低功率',(await self.receive(ws,'ok'))['message'])
        self.assertFalse(self.channel.tx_at_max_power or self.channel.tx_at_med_power)
        self.assertEqual(self.channel.rx_freq,438.5)
        self.assertEqual(len(list((Path(self.tmp.name)/'backups').glob('*-power-ch0.json'))),3)
        await ws.close()

    async def test_power_rejects_lock_and_live_transmission(self):
        await self.login();await self.fake_gateway()
        ws=await self.control()
        self.channel.fixed_tx_power=True
        await ws.send_json(dict(type='power',channel=0,level='high'))
        self.assertIn('锁定',(await self.receive(ws,'error'))['message'])
        self.channel.fixed_tx_power=False;self.local_tx=True
        await ws.send_json(dict(type='power',channel=0,level='high'))
        self.assertIn('正在发射',(await self.receive(ws,'error'))['message'])
        self.assertFalse(self.channel.tx_at_max_power)
        self.assertEqual(len(list((Path(self.tmp.name)/'backups').glob('*-power-ch0.json'))),0)
        await ws.close()

    async def test_power_targets_voice_main_during_aprs_monitor(self):
        self.forced_status=4;self.monitor_locked=True
        await self.login();await self.fake_gateway()
        ws=await self.control()
        await ws.send_json(dict(type='power',channel=4,level='high'))
        self.assertIn('主信道已变化',(await self.receive(ws,'error'))['message'])
        await ws.send_json(dict(type='power',channel=0,level='high'))
        self.assertIn('高功率',(await self.receive(ws,'ok'))['message'])
        self.assertEqual(self.app['radio'].status['channel'],4)
        self.assertEqual(self.app['radio'].active_channel(),0)
        await ws.close()

    async def test_ptt_ownership_audio_disconnect_and_watchdog(self):
        await self.login();await self.fake_gateway()
        owner=await self.control();other=await self.control()
        await owner.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(owner,'ptt'))['active'])
        await other.send_json({'type':'ptt_start'})
        self.assertIn('占用',(await self.receive(other,'error'))['message'])
        await other.send_bytes(bytes(1280))
        self.assertEqual(self.app['radio'].tx_samples,0)
        await owner.send_bytes(bytes(1280))
        await asyncio.sleep(.06)
        self.assertTrue(any(isinstance(msg,bytes) and msg.startswith(b'\x02\x7e\x00') for msg in self.received))
        self.assertEqual(self.app['radio'].tx_samples,640)
        await owner.close()
        for _ in range(30):
            if self.app['radio'].owner is None:break
            await asyncio.sleep(.02)
        self.assertIsNone(self.app['radio'].owner)
        await other.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(other,'ptt'))['active'])
        self.app['radio'].started=time.monotonic()-61
        self.assertFalse((await self.receive(other,'ptt'))['active'])
        self.assertIn('disarm',self.received)
        await other.close()

    async def test_receive_audio_reaches_browser_and_recording(self):
        await self.login();await self.fake_gateway()
        radio=self.app['radio']
        radio.settings.update(channel_a=0,channel_b=1,selected_vfo=1,dual_watch=True)
        self.channel.name_str='RELAY'
        radio.channels[0]['name']='RELAY'
        ws=await self.control()
        audio=await self.audio_client()
        encoder=SbcEncoder()
        encoded=encoder.encode(bytes(128000))
        await self.gateway.send_bytes(b'\x02'+audio_data(encoded)+END)
        pcm=0
        while True:
            msg=await asyncio.wait_for(audio.receive(),3)
            if msg.type==WSMsgType.BINARY:
                pcm+=len(msg.data)
            elif msg.type==WSMsgType.TEXT and json.loads(msg.data).get('type')=='audio_end':
                break
        self.assertGreaterEqual(pcm,5000)
        files=await (await self.client.get(self.server.make_url('/recordings'))).json()
        self.assertEqual(len(files),1)
        self.assertEqual(files[0]['source'],dict(side='A',channel_id=0,channel_name='RELAY'))
        r=await self.client.get(self.server.make_url('/recordings/'+files[0]['name']))
        self.assertEqual(r.status,200)
        self.assertEqual((await r.read())[:4],b'OggS')
        await audio.close()
        await ws.close()

    async def test_rx_command_three_and_microphone_inactivity(self):
        await self.login();await self.fake_gateway()
        ws=await self.control()
        audio=await self.audio_client()
        encoded=SbcEncoder().encode(bytes(6400))
        await self.gateway.send_bytes(b'\x02\x7e\x03'+p.escape_bytes(encoded)+b'\x7e')
        while True:
            msg=await asyncio.wait_for(audio.receive(),2)
            if msg.type==WSMsgType.BINARY:
                self.assertGreater(len(msg.data),0);break
        await ws.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(ws,'ptt'))['active'])
        self.app['radio'].last_pcm=time.monotonic()-2
        self.assertFalse((await self.receive(ws,'ptt'))['active'])
        await audio.close()
        await ws.close()

    async def test_rx_squelch_burst_after_ptt_release_is_muted(self):
        """松手后电台切回接收的满幅爆音不应进监听/录音，窗口过后接收恢复正常。"""
        await self.login();await self.fake_gateway()
        ws=await self.control()
        audio=await self.audio_client()
        await ws.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(ws,'ptt'))['active'])
        await ws.send_json({'type':'ptt_stop'})
        self.assertFalse((await self.receive(ws,'ptt'))['active'])
        radio=self.app['radio']
        # 屏蔽窗口内到的接收音频：浏览器收不到二进制音频，也不生成 rx 录音
        await self.gateway.send_bytes(b'\x02'+audio_data(SbcEncoder().encode(bytes(12800)))+END)
        got=0;deadline=time.monotonic()+0.3
        while time.monotonic()<deadline:
            try:
                msg=await asyncio.wait_for(audio.receive(),max(.01,deadline-time.monotonic()))
            except asyncio.TimeoutError:
                break
            if msg.type==WSMsgType.BINARY:got+=len(msg.data)
        self.assertEqual(got,0)
        rx_files=[p for p in (Path(self.tmp.name)/'recordings').iterdir()
                  if '-rx-' in p.name and p.suffix in ('.ogg','.wav')]
        self.assertEqual(rx_files,[])
        # 窗口过后同一路径仍能正常播放（排除误伤正常接收）
        radio.tx_end_at=time.monotonic()-RX_TAIL_GUARD-0.05
        await self.gateway.send_bytes(b'\x02'+audio_data(SbcEncoder().encode(bytes(12800)))+END)
        got=0
        while True:
            msg=await asyncio.wait_for(audio.receive(),3)
            if msg.type==WSMsgType.BINARY:got+=len(msg.data)
            elif msg.type==WSMsgType.TEXT and json.loads(msg.data).get('type')=='audio_end':break
        self.assertGreater(got,0)
        await audio.close()
        await ws.close()

    async def test_short_voice_audio_flushes_and_recording_keeps_full_pcm(self):
        await self.login();await self.fake_gateway()
        audio=await self.audio_client('voice')
        await self.gateway.send_bytes(b'\x02'+audio_data(SbcEncoder().encode(bytes(1280)))+END)
        count=0
        while True:
            msg=await asyncio.wait_for(audio.receive(),3)
            if msg.type==WSMsgType.BINARY:count+=len(msg.data)
            elif msg.type==WSMsgType.TEXT and json.loads(msg.data).get('type')=='audio_end':break
        self.assertEqual(count,320) # 20ms at 16kHz, 8 bit
        files=self.app['radio'].recorder.files()
        self.assertEqual(files,[])  # sub-second recordings are intentionally hidden
        await audio.close()

    async def test_fast_listener_receives_whole_burst_without_scheduler_drops(self):
        await self.login();await self.fake_gateway()
        audio=await self.audio_client('pcm')
        await self.gateway.send_bytes(b'\x02'+audio_data(SbcEncoder().encode(bytes(64000)))+END)
        count=0
        while True:
            msg=await asyncio.wait_for(audio.receive(),3)
            if msg.type==WSMsgType.BINARY:count+=len(msg.data)
            elif msg.type==WSMsgType.TEXT and json.loads(msg.data).get('type')=='audio_end':break
        self.assertEqual(count,64000)
        self.assertEqual(sum(s.dropped for s in self.app['radio'].listeners),0)
        await audio.close()

    async def test_slow_audio_listener_does_not_block_fast_listener_or_recording(self):
        class Socket:
            def __init__(self,block=False):
                self.closed=False;self.frames=[];self.started=asyncio.Event();self.gate=asyncio.Event()
                if not block:self.gate.set()
            async def send_bytes(self,data):
                self.started.set();await self.gate.wait();self.frames.append(data)
            async def send_json(self,data):pass
            async def close(self,**kwargs):self.closed=True
        slow_ws,fast_ws=Socket(True),Socket()
        slow,fast=AudioSubscriber(slow_ws,'pcm'),AudioSubscriber(fast_ws,'pcm')
        radio=self.app['radio'];radio.listeners.update((slow,fast));slow.start();fast.start()
        pcm=bytes(1280)
        try:
            radio.record('rx',pcm);await radio.queue_playback(pcm)
            await asyncio.wait_for(slow_ws.started.wait(),1)
            for _ in range(80):
                radio.record('rx',pcm);await radio.queue_playback(pcm);await asyncio.sleep(.001)
            self.assertTrue(fast_ws.frames)
            self.assertFalse(slow_ws.frames)
            self.assertLessEqual(slow.queue.qsize(),AudioSubscriber.QUEUE_PACKETS)
            self.assertGreater(slow.dropped,0)
            radio.recorder.close()
            file=radio.recorder.files()[0]['name']
            self.assertAlmostEqual(recording_duration(Path(self.tmp.name)/'recordings'/file),
                                   81*640/RATE,delta=.1)
        finally:
            radio.listeners.difference_update((slow,fast));await slow.close();await fast.close()


    async def test_opus_recording_exports_wav_and_transcribes(self):
        await self.login()
        radio=self.app['radio']
        radio.record('rx',bytes(RATE*4))
        radio.recorder.close()
        item=radio.recorder.files()[0]
        self.assertTrue(item['name'].endswith('.ogg'),'recordings are stored as Opus')
        response=await self.client.get(self.server.make_url('/recordings/'+item['name']))
        self.assertEqual(response.status,200)
        self.assertEqual((await response.read())[:4],b'OggS','playback must stream the stored Opus')
        response=await self.client.get(self.server.make_url('/recordings/'+item['name']+'?format=wav'))
        self.assertEqual(response.status,200)
        self.assertEqual((await response.read())[:4],b'RIFF','the export endpoint must hand out WAV')
        response=await self.client.get(self.server.make_url('/recordings/'+item['name']+'?format=opus'))
        self.assertEqual(response.status,200)
        self.assertEqual((await response.read())[:4],b'OggS','Opus export of a stored Opus is the file itself')
        self.assertIn('attachment',response.headers.get('Content-Disposition',''))
        self.assertIn('.ogg',response.headers.get('Content-Disposition',''))
        seen=[]
        class FakeTranscriber:
            async def transcribe(self,path):
                seen.append((Path(path),Path(path).is_file()))
                return '测试语音'
        radio.transcriber=FakeTranscriber()
        response=await self.client.post(
            self.server.make_url('/recordings/'+item['name']+'/transcribe'),headers=self.headers,json={})
        self.assertEqual(response.status,200)
        self.assertEqual((await response.json())['text'],'测试语音')
        path,existed=seen[0]
        self.assertEqual(path.suffix,'.wav','ASR must receive a WAV copy')
        self.assertTrue(existed)
        self.assertFalse(path.exists(),'the temporary WAV must be cleaned up')

    async def test_legacy_wav_recording_exports_opus(self):
        await self.login()
        radio=self.app['radio']
        name='20260101T000000-rx-deadbeef.wav'
        target=radio.recorder.directory/name
        with wave.open(str(target),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE)
            wav.writeframes(bytes(RATE*2))
        response=await self.client.get(self.server.make_url('/recordings/'+name+'?format=opus'))
        self.assertEqual(response.status,200)
        body=await response.read()
        self.assertEqual(body[:4],b'OggS','a legacy WAV must be encoded to Opus on export')
        self.assertLess(len(body),RATE*2//4,'the Opus export must be far smaller than the 32 kHz WAV')
        self.assertIn('.ogg',response.headers.get('Content-Disposition',''))

    async def test_system_api_shows_server_gateway_radio_and_tailscale(self):
        self.assertEqual(
            (await self.client.get(self.server.make_url('/api/system'))).status, 401)
        await self.login()
        response = await self.client.get(self.server.make_url('/api/system'))
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['server']['online'])
        self.assertEqual(data['server']['version'], SERVER_VERSION)
        self.assertEqual(data['server']['lan_url'], 'http://127.0.0.1:8081')
        self.assertFalse(data['gateway']['connected'])
        self.assertTrue(data['radio']['recording'])
        self.assertTrue(data['radio']['tx_enabled'])
        self.assertFalse(data['radio']['ptt_active'])
        self.assertTrue(data['tailscale']['installed'])
        self.assertEqual(data['tailscale']['backend_state'], 'NeedsLogin')
        self.assertTrue(data['tailscale']['login_url'])
        self.assertEqual(self.app['radio'].owner, None)
        self.assertEqual(self.app['radio'].tx_samples, 0)

    async def test_signal_monitor_snapshot_and_clear_are_receive_only(self):
        await self.login()
        radio = self.app['radio']
        monitor = radio.snapshot()['monitor']
        self.assertIn('APRS 1200 baud', monitor['capabilities'])
        self.assertIn('AX.25', monitor['capabilities'])
        self.assertIn('DTMF', monitor['capabilities'])
        self.assertIn('CTCSS', monitor['capabilities'])
        self.assertFalse(radio.owner is not None)

        # Seed one completed event without touching the radio transport. The
        # clear command must only erase analyzer state and never request PTT.
        with radio.signal_monitor._lock:
            radio.signal_monitor._events.appendleft(dict(
                kind='dtmf', title='DTMF 123', summary='test',
                source=dict(side='B', channel_id=2, channel_name='测试信道')))
            radio.signal_monitor._total_events = 1
            radio.signal_monitor._revision += 1

        ws = await self.control()
        await self.receive(ws, 'status')
        await ws.send_json({'type': 'monitor_clear'})
        ok = await self.receive(ws, 'ok')
        self.assertIn('识别历史已清空', ok['message'])
        cleared = radio.snapshot()['monitor']
        self.assertEqual(cleared['event_count'], 0)
        self.assertEqual(cleared['events'], [])
        self.assertIsNone(radio.owner)
        self.assertEqual(radio.tx_samples, 0)
        await ws.close()

    async def test_dual_watch_keeps_slots_selected_vfo_and_supports_channel_name(self):
        self.forced_status=4;self.monitor_locked=True
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2
        ws=await self.control()
        await self.receive(ws,'status')

        await ws.send_json({'type':'dual_watch','enabled':True})
        ok=await self.receive(ws,'ok')
        self.assertIn('双守候已开启',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=0,selected_vfo=1,dual_watch=True,scan=False))
        self.assertEqual((radio.active_channel(),radio.snapshot()['rx_channel'],radio.snapshot()['tx_channel']),(0,4,0))
        self.assertEqual(len(list(radio.backups.glob('*-settings-dual-watch.json'))),1)

        await ws.send_json({'type':'set_watch_channel','side':'A','channel':1})
        ok=await self.receive(ws,'ok')
        self.assertIn('A 路守候信道已切换',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=1,channel_b=0,selected_vfo=1,dual_watch=True,scan=False))

        await ws.send_json({'type':'set_watch_channel','side':'B','channel':1})
        ok=await self.receive(ws,'ok')
        self.assertIn('B 路守候信道已切换',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=1,channel_b=1,selected_vfo=1,dual_watch=True,scan=False))
        self.assertEqual(radio.active_channel(),1)
        self.forced_status=1
        radio.status=status_dict(await radio.rpc(20))
        self.assertEqual(radio.snapshot()['rx_side'],'A/B')
        self.forced_status=4
        radio.status=status_dict(await radio.rpc(20))
        self.assertEqual(self.channel_writes,0)
        self.assertEqual(len(list(radio.backups.glob('*-settings-watch-channel.json'))),2)

        self.channel.name_str='OLD'
        await ws.send_json({'type':'tune','channel':1,'rx':439.125,'tx':431.125,'name':'RELAY'})
        ok=await self.receive(ws,'ok')
        self.assertIn('频率、名称、功率与亚音',ok['message'])
        self.assertEqual(self.channel.name_str,'RELAY')
        self.assertEqual(radio.channels[1]['name'],'RELAY')
        self.assertFalse(radio.channels[1]['empty'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings))['channel_a'],1)
        await ws.close()

    async def test_tail_elim_ws_action_flips_firmware_bit(self):
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'tail_elim','enabled':True})
        ok=await self.receive(ws,'ok')
        self.assertIn('尾音消除已开启',ok['message'])
        self.assertTrue(settings_dict(bytes(self.settings))['tail_elim'])
        self.assertTrue(radio.snapshot()['settings']['tail_elim'])
        self.assertEqual(len(list(radio.backups.glob('*-settings-tail-elim.json'))),1)
        await ws.send_json({'type':'tail_elim','enabled':False})
        ok=await self.receive(ws,'ok')
        self.assertIn('尾音消除已关闭',ok['message'])
        self.assertFalse(settings_dict(bytes(self.settings))['tail_elim'])
        self.assertFalse(radio.snapshot()['settings']['tail_elim'])
        await ws.send_json({'type':'tail_elim','enabled':'yes'})
        error=await self.receive(ws,'error')
        self.assertIn('尾音消除',error['message'])
        await ws.close()

    async def test_single_watch_card_switch_preserves_both_lines(self):
        self.settings[0]=0x01
        self.forced_status=0
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'select_single_watch','side':'B'})
        ok=await self.receive(ws,'ok')
        self.assertIn('单守线路已切换到 B',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=1,channel_b=0,selected_vfo=0,dual_watch=False,scan=False))
        snap=radio.snapshot()
        self.assertEqual((snap['single_watch_side'],snap['active_channel']),('B',1))

        await ws.send_json({'type':'dual_watch','enabled':True})
        await self.receive(ws,'ok')
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=1,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual(radio.snapshot()['single_watch_side'],'A')
        self.assertEqual(radio.active_channel(),1)

        await ws.send_json({'type':'dual_watch','enabled':False})
        await self.receive(ws,'ok')
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=1,selected_vfo=0,dual_watch=False,scan=False))
        await ws.send_json({'type':'select_single_watch','side':'B'})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'select_single_watch','side':'A'})
        await self.receive(ws,'ok')
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=1,selected_vfo=0,dual_watch=False,scan=False))
        self.assertEqual(radio.snapshot()['single_watch_side'],'A')
        await ws.close()

    async def test_single_watch_switch_relatches_stale_transmit_latch(self):
        """A firmware working channel that lags behind the slot swap must be re-latched."""
        self.settings[0]=0x01
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2
        ws=await self.control();await self.receive(ws,'status')
        # Firmware keeps reporting the previous line as its working channel.
        self.forced_status=0;self.monitor_locked=True
        await ws.send_json({'type':'select_single_watch','side':'B'})
        ok=await self.receive(ws,'ok')
        self.assertIn('单守线路已切换到 B',ok['message'])
        self.assertIn('重同步',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),
                         dict(channel_a=1,channel_b=0,selected_vfo=0,dual_watch=False,scan=False))
        self.assertEqual((radio.snapshot()['tx_side'],radio.snapshot()['tx_channel']),('B',1))
        # The re-latch round trip writes dual watch on and off again.
        self.assertEqual(len(list(radio.backups.glob('*-settings-single-watch-tx-latch.json'))),2)

        # A firmware that already follows the swap must not be touched twice.
        self.forced_status=None;self.monitor_locked=False
        await ws.send_json({'type':'select_single_watch','side':'A'})
        ok=await self.receive(ws,'ok')
        self.assertNotIn('重同步',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),
                         dict(channel_a=0,channel_b=1,selected_vfo=0,dual_watch=False,scan=False))
        self.assertEqual(radio.snapshot()['tx_side'],'A')
        self.assertEqual(len(list(radio.backups.glob('*-settings-single-watch-tx-latch.json'))),2)
        await ws.close()

    async def test_mulaw_uplink_is_normalised_to_32k_for_sbc_and_recording(self):
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2;radio.tx_enabled=True
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(ws,'ptt'))['active'])
        self.received.clear()
        await ws.send_bytes(bytes([0x7F])*320)   # 20 ms of 16 kHz mu-law
        for _ in range(20):
            await asyncio.sleep(.05)
            if any(isinstance(item,(bytes,bytearray)) for item in self.received):break
        audio=[item for item in self.received if isinstance(item,(bytes,bytearray))]
        self.assertTrue(audio,'mu-law uplink must reach the radio as SBC audio')
        self.assertEqual(radio.tx_samples,640,'one 20 ms mu-law frame is 20 ms of 32 kHz audio')
        self.received.clear()
        await ws.send_bytes(bytes(1280))          # legacy 32 kHz PCM frame
        for _ in range(20):
            await asyncio.sleep(.05)
            if any(isinstance(item,(bytes,bytearray)) for item in self.received):break
        self.assertEqual(radio.tx_samples,1280,'the legacy 32 kHz PCM frame must still be accepted')
        await ws.send_json({'type':'ptt_stop'})
        self.assertFalse((await self.receive(ws,'ptt'))['active'])
        await ws.close()

    async def test_transmit_lease_survives_a_stalled_control_client(self):
        """A blocked broadcast must not starve the gateway lease (PTT drops at 1.2 s)."""
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2;radio.tx_enabled=True
        ws=await self.control();await self.receive(ws,'status')
        class Stalled:
            closed=False
            def __init__(self):self.gate=asyncio.Event()
            async def send_json(self,msg):await self.gate.wait()
            async def close(self,**kwargs):self.closed=True
        stalled=Stalled();radio.clients.add(stalled)
        try:
            await ws.send_json({'type':'ptt_start'})
            self.assertTrue((await self.receive(ws,'ptt'))['active'])
            self.received.clear()
            # Keep the microphone "alive" so only the lease path is under test.
            for _ in range(8):
                await asyncio.sleep(.2)
                radio.last_pcm=time.monotonic()
            self.assertIsNotNone(radio.owner,'PTT must survive while the stalled client blocks broadcast')
            self.assertGreaterEqual(self.received.count('lease'),5,
                                    'the gateway must still receive leases on a fixed cadence')
            await ws.send_json({'type':'ptt_stop'})
            self.assertFalse((await self.receive(ws,'ptt'))['active'])
        finally:
            radio.clients.discard(stalled)
        await ws.close()

    async def test_ptt_release_tells_the_operator_why(self):
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2;radio.tx_enabled=True
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(ws,'ptt'))['active'])
        radio.last_pcm=time.monotonic()-2
        end=await self.receive(ws,'ptt_end')
        self.assertIn('麦克风音频',end['reason'])
        self.assertFalse((await self.receive(ws,'ptt'))['active'])
        await ws.close()

    async def test_ptt_keepalive_survives_uplink_backpressure(self):
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2;radio.tx_enabled=True
        ws=await self.control();await self.receive(ws,'status')
        await ws.send_json({'type':'ptt_start'})
        self.assertTrue((await self.receive(ws,'ptt'))['active'])
        self.received.clear()
        # No audio frames arrive, but the client reports uplink backpressure.
        for _ in range(6):
            await asyncio.sleep(.2)
            await ws.send_json({'type':'ptt_keepalive'})
        self.assertIsNotNone(radio.owner,'PTT must survive while the client skips audio frames')
        self.assertEqual(self.received.count('ptt_end'),0,'watchdog must not end PTT during backpressure')
        await ws.send_json({'type':'ptt_stop'})
        self.assertFalse((await self.receive(ws,'ptt'))['active'])
        await ws.close()

    async def test_dual_watch_ptt_follows_selected_vfo_not_receive_channel(self):
        self.forced_status=4;self.monitor_locked=True;self.disabled_channels={0}
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=2;radio.tx_enabled=True
        ws=await self.control()
        await self.receive(ws,'status')
        await ws.send_json({'type':'dual_watch','enabled':True})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'set_watch_channel','side':'B','channel':1})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'select_tx_vfo','vfo':'B'})
        await self.receive(ws,'ok')
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=1,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual(radio.active_channel(),1)

        # currChId returning to A while B is the selected VFO must not move PTT.
        self.forced_status=0
        await ws.send_json({'type':'ptt_start'})
        ptt=await self.receive(ws,'ptt')
        self.assertTrue(ptt['active'])
        self.assertIn('arm',self.received)
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=1,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual(radio.active_channel(),1)
        self.assertEqual(self.channel_writes,0)
        await ws.send_json({'type':'ptt_stop'})
        stopped=await self.receive(ws,'ptt')
        self.assertFalse(stopped['active'])
        await ws.close()

    async def test_set_watch_channel_changes_only_requested_slot(self):
        self.forced_status=4;self.monitor_locked=True
        await self.login();await self.fake_gateway()
        radio=self.app['radio'];radio.info['channel_count']=3
        ws=await self.control()
        await self.receive(ws,'status')
        await ws.send_json({'type':'dual_watch','enabled':True})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'set_watch_channel','side':'A','channel':1})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'set_watch_channel','side':'B','channel':2})
        await self.receive(ws,'ok')
        await ws.send_json({'type':'select_tx_vfo','vfo':'B'})
        await self.receive(ws,'ok')
        expected=dict(channel_a=1,channel_b=2,selected_vfo=2,dual_watch=True,scan=False)
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),expected)
        self.assertEqual((radio.active_channel(),radio.snapshot()['rx_channel']),(2,4))
        self.forced_status=1
        radio.status=status_dict(await radio.rpc(20))
        self.assertEqual(radio.snapshot()['rx_side'],'A')
        self.forced_status=2
        radio.status=status_dict(await radio.rpc(20))
        self.assertEqual(radio.snapshot()['rx_side'],'B')
        self.forced_status=4
        radio.status=status_dict(await radio.rpc(20))
        self.assertIsNone(radio.snapshot()['rx_side'])

        await ws.send_json({'type':'set_watch_channel','side':'A','channel':0})
        ok=await self.receive(ws,'ok')
        self.assertIn('A 路守候信道已切换',ok['message'])
        self.assertEqual(settings_dict_without_squelch(bytes(self.settings)),dict(channel_a=0,channel_b=2,selected_vfo=2,dual_watch=True,scan=False))
        self.assertEqual((radio.active_channel(),radio.snapshot()['rx_channel']),(2,4))
        self.assertEqual(self.channel_writes,0)
        await ws.close()

    async def test_channel_pages_expose_dual_watch_and_channel_name(self):
        remote=await (await self.client.get(self.server.make_url('/'))).text()
        local=await (await self.client.get(self.server.make_url('/local-webview'))).text()
        for page in (remote,local):
            self.assertIn('id="dualWatch"',page)
            self.assertIn('id="dualWatchNote"',page)
            self.assertIn('select_tx_vfo',page)
            self.assertIn('set_watch_channel',page)
            if page is remote:
                self.assertIn('file.durationSeconds!==null&&file.durationSeconds>=1',page)
                self.assertIn("row.querySelector('.voice-menu')",page)
                self.assertIn("recordingUrl(meta.name)+'/transcribe'",page)
                self.assertIn("recordingUrl(meta.name)+'/morse'",page)
                self.assertNotIn('recordingTranscribeAll',page)
                self.assertIn('watch-active',page)
                self.assertIn('select_single_watch',page)
                self.assertIn('c.id===s.active_channel',page)
                self.assertIn("$('channel').addEventListener('change'",page)
                self.assertIn('orientation:landscape',page)
            if page is remote:
                self.assertIn("$('dualWatch').addEventListener('change'",page)
                self.assertIn("type:'dual_watch',enabled:!enabled",page)
        self.assertIn('id="liveStatusGrid"',remote)
        self.assertNotIn('Live Radio',remote)
        self.assertNotIn('status-line-sub',remote)
        self.assertIn('id="mode"',remote)
        self.assertIn('grid-template-columns:repeat(6,minmax(0,1fr))',remote)
        self.assertIn('id="tab-room"',remote)
        self.assertIn('id="panel-room"',remote)
        self.assertIn('id="tab-monitor"', remote)
        self.assertIn('id="panel-monitor"', remote)
        self.assertIn('id="monitorClear"', remote)
        self.assertIn("type:'monitor_clear'", remote)
        self.assertIn('只分析已经收到的接收音频，不打开 PTT、不写电台设置', remote)
        self.assertIn('.channels-panel{display:grid;min-height:calc(100dvh - 112px',remote)
        self.assertIn('overflow:hidden',remote)
        self.assertIn('function switchSingleWatchLine',remote)
        self.assertIn("send({type:'select_single_watch',side})",remote)
        self.assertNotIn('N1 内网服务器',remote)
        self.assertNotIn('接收常开 · 静音不影响录音',remote)
        for id in ('liveTxCard','liveRxCard','liveTxRadio0','liveTxRadio1','liveTxChannelSelect','liveRxChannelSelect'):
            self.assertIn(f'id="{id}"',remote)
        self.assertIn('PTT 主发射',remote)
        self.assertIn('A 路守候信道',remote)
        self.assertIn('B 路守候信道',remote)
        self.assertIn("type:'select_tx_vfo',vfo",remote)
        self.assertIn("type:'set_watch_channel',side",remote)
        self.assertIn('等待信号',remote)
        self.assertIn('正在接收',remote)
        self.assertIn('id="liveRxSide"',remote)
        self.assertIn('rx_side',remote)
        self.assertIn('liveSlotSelections',remote)
        self.assertIn("syncLiveChannelSelect('liveTxChannelSelect',channels,displayChannelA,'A',liveTxRegion,liveRegionMap)",remote)
        self.assertIn("syncLiveChannelSelect('liveRxChannelSelect',channels,displayChannelB??rxReported,'B',liveRxRegion,liveRegionMap)",remote)
        self.assertIn('id="rxMute"',remote)
        self.assertIn('id="tab-channels"',remote)
        self.assertIn('id="panel-channels"',remote)
        self.assertIn('id="channelDelete"',remote)
        self.assertIn('id="channelname"',remote)
        for id in ('pttVfoA','pttVfoB','slotASelect','slotAApply','slotBSelect','slotBApply'):
            self.assertIn(f'id="{id}"',local)
        self.assertIn('PTT 主发射 VFO',local)
        self.assertIn('A 路守候信道',local)
        self.assertIn('B 路守候信道',local)
        self.assertNotIn('select_tx_channel',local)
        self.assertIn('function hasOption',local)
        self.assertIn('channelSelectManual',local)
        self.assertIn('slotAManual',local)
        self.assertIn('slotBManual',local)
        self.assertIn('rx_side',local)
        self.assertIn('id="channelName"',local)
        self.assertIn('id="channelNameSave"',local)
        self.assertIn('function fillChannelName',local)
        self.assertIn("type:'tune',channel:id,rx:c.rx,tx:c.tx,name:name",local)
        for page in (remote,local):
            self.assertIn('function channelNameBytes',page)
            self.assertIn('channelNameBytes(name)>10',page)
        self.assertNotIn('new TextEncoder(',remote)
        self.assertNotIn('new TextEncoder(',local)
        self.assertNotIn('=>',local)

    async def test_local_webview_is_standalone_android_compatible_page(self):
        response = await self.client.get(self.server.make_url('/local-webview'))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get('Cache-Control'), 'no-cache')
        html = await response.text()
        self.assertIn('<title>N1 本机操作页面</title>', html)
        response = await self.client.get(self.server.make_url('/natural-voice.js'))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get('Cache-Control'), 'no-cache')
        script = await response.text()
        self.assertIn("version:'td-psola-es5-1'", script)
        self.assertIn('fadeEdges', script)
        self.assertIn('id="voiceEffect"', html)
        self.assertIn('<option value="original">原声</option>', html)
        for value in ('sweetA','sweetB','sweetC','sweetD','loliA','loliB','matureA','matureB','deepA','deepB','deepC','deepD'):
            self.assertIn(f'<option value="{value}">', html)
        self.assertNotIn('<option value="robot">', html)
        self.assertNotIn('robotOsc', html)
        self.assertIn("data.type==='buffer'", html)
        self.assertIn('levelPercent', html)
        self.assertIn("text('rssiText',levelPercent", html)
        self.assertIn('webkitGetUserMedia', html)
        self.assertIn('micFilter.frequency.value=6500', html)
        self.assertIn('micMute.gain.value=0', html)
        self.assertIn('createNaturalVoiceNode', html)
        self.assertNotIn('remote_ptu', html)
        self.assertNotIn('pTTPlaceholder', html)
        self.assertNotIn('AudioWorklet', html)

    async def test_recording_bubbles_defer_audio_download_until_play(self):
        response = await self.client.get(self.server.make_url('/'))
        self.assertEqual(response.status, 200)
        html = await response.text()
        self.assertIn("play.className='voice-play'", html)
        self.assertIn('.voice-play{', html)
        self.assertIn('function startRecordingPlayback', html)
        self.assertIn('play.onclick=()=>startRecordingPlayback(meta,row)', html)
        self.assertIn("audio.preload='none';audio.src=recordingUrl(meta.name)", html)
        self.assertNotIn("audio.preload='auto'", html)
        self.assertNotIn("audio.preload='metadata'", html)
        bubble_block = html[html.index('function createRecordingMessage'):html.index('function ensureRecordingDay')]
        self.assertNotIn("createElement('audio')", bubble_block)
        self.assertNotIn('audio.src=', bubble_block)
        # The page only shows the recording length; tail decoding happens on
        # the N1 box itself, so bubbles never render signal result boxes.
        self.assertIn("detail.append(document.createTextNode('录音长度 '+recordingDuration(meta)))", bubble_block)
        self.assertNotIn('voice-signal', html)
        self.assertNotIn('/signal', html)
        self.assertIn('async def signal_worker()', (Path(__file__).parent / 'app.py').read_text(encoding='utf-8'))

    async def test_clear_channel_backs_up_writes_empty_and_reads_back(self):
        await self.login(); await self.fake_gateway()
        radio = self.app['radio']
        radio.info['channel_count'] = 32
        self.assertEqual(radio.active_channel(), 0)
        ws = await self.control()
        await self.receive(ws, 'status')

        await ws.send_json({'type':'clear_channel','channel':0,'confirm':True})
        ok = await self.receive(ws, 'ok')
        self.assertIn('第 1 信道已从电台删除', ok['message'])
        self.assertEqual(self.channel_writes, 1)  # settings migration then target channel clear
        migrated = settings_dict_without_squelch(bytes(self.settings))
        self.assertEqual((migrated['channel_a'], migrated['channel_b']), (1, 1))

        radio.owner = object()
        try:
            await ws.send_json({'type':'clear_channel','channel':3,'confirm':True})
            error = await self.receive(ws, 'error')
            self.assertIn('发射中', error['message'])
            self.assertEqual(self.channel_writes, 1)
        finally:
            radio.owner = None

        self.local_tx = True
        await ws.send_json({'type':'clear_channel','channel':3,'confirm':True})
        error = await self.receive(ws, 'error')
        self.assertIn('发射中', error['message'])
        self.assertEqual(self.channel_writes, 1)
        self.local_tx = False

        await ws.send_json({'type':'clear_channel','channel':3,'confirm':False})
        error = await self.receive(ws, 'error')
        self.assertIn('明确确认', error['message'])
        self.assertEqual(self.channel_writes, 1)

        before = bytearray(self.channel.to_bytes())
        before[0] = 3
        before = bytes(before)
        await ws.send_json({'type':'clear_channel','channel':3,'confirm':True})
        ok = await self.receive(ws, 'ok')
        self.assertIn('第 4 信道已从电台删除', ok['message'])
        self.assertEqual(self.channel_writes, 2)
        cleared = radio.channels[3]
        self.assertEqual((cleared['id'], cleared['rx'], cleared['tx'], cleared['name'], cleared['empty']), (3, 0, 0, '', True))
        self.assertEqual((cleared['power'], cleared['rx_sub_audio'], cleared['tx_sub_audio']), ('high', None, None))

        backups = list(radio.backups.glob('*-clear-ch3.json'))
        self.assertEqual(len(backups), 1)
        backup = json.loads(backups[0].read_text(encoding='utf-8'))
        self.assertEqual(backup['action'], 'clear_channel')
        self.assertEqual(bytes.fromhex(backup['payload_hex']), before)

        for _ in range(10):
            status = await self.receive(ws, 'status')
            cleared_channels = [c for c in status.get('channels', []) if c.get('id') == 3]
            if cleared_channels and cleared_channels[0]['rx'] == 0 and cleared_channels[0]['tx'] == 0:
                break
        else:
            self.fail('删除后的广播状态未送达控制连接')
        await ws.close()

    async def test_tx_switch_requires_confirmation_and_persists_without_ptt(self):
        await self.login()
        response = await self.client.post(
            self.server.make_url('/api/settings/tx'), headers=self.headers,
            json={'enabled': False})
        self.assertEqual(response.status, 200)
        self.assertFalse(self.app['radio'].tx_enabled)
        response = await self.client.post(
            self.server.make_url('/api/settings/tx'), headers=self.headers,
            json={'enabled': True})
        self.assertEqual(response.status, 400)
        self.assertFalse(self.app['radio'].tx_enabled)

        response = await self.client.post(
            self.server.make_url('/api/settings/tx'), headers=self.headers,
            json={'enabled': True, 'confirm': True})
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['tx_enabled'])
        self.assertTrue(self.app['radio'].tx_enabled)
        self.assertIsNone(self.app['radio'].owner)
        self.assertEqual(self.app['radio'].tx_samples, 0)
        self.assertNotIn('arm', self.received)

        env = self.env_path.read_text(encoding='utf-8')
        self.assertIn('TX_ENABLED=true\n', env)
        self.assertIn('PORT=8081\n', env)
        self.assertIn('GATEWAY_TOKEN=' + 'g'*32 + '\n', env)
        self.assertIn('CONTROL_TOKEN=' + 'c'*32 + '\n', env)
        self.assertIn('SECURE_COOKIE=false\n', env)
        self.assertIn('DATA_DIR=' + self.tmp.name + '\n', env)

        response = await self.client.post(
            self.server.make_url('/api/settings/tx'), headers=self.headers,
            json={'enabled': False})
        self.assertEqual(response.status, 200)
        self.assertFalse(self.app['radio'].tx_enabled)
        env = self.env_path.read_text(encoding='utf-8')
        self.assertIn('TX_ENABLED=false\n', env)
        self.assertIn('PORT=8081\n', env)
        self.assertIsNone(self.app['radio'].owner)
        self.assertEqual(self.app['radio'].tx_samples, 0)
        self.assertNotIn('arm', self.received)

    async def test_tailscale_login_and_serve_apis(self):
        self.assertEqual(
            (await self.client.post(self.server.make_url('/api/tailscale/login'),
                                    headers=self.headers)).status, 401)
        await self.login()
        response = await self.client.post(
            self.server.make_url('/api/tailscale/login'), headers=self.headers)
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(self.ts.login_calls, 1)
        self.assertTrue(data['tailscale']['login_url'])
        self.assertEqual(data['tailscale']['backend_state'], 'NeedsLogin')

        response = await self.client.post(
            self.server.make_url('/api/tailscale/serve'), headers=self.headers)
        self.assertEqual(response.status, 200)
        data = await response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(self.ts.serve_calls, 1)
        self.assertTrue(data['tailscale']['online'])
        self.assertTrue(data['tailscale']['serve_enabled'])
        self.assertEqual(self.app['radio'].tx_samples, 0)
        self.assertNotIn('arm', self.received)

class MorseDecoderTests(unittest.TestCase):
    """The decoder must not assume a 700 Hz sidetone: BR4AA sent at 880 Hz and the
    old fixed-frequency slice heard two dots out of 'DE BR4AA'."""

    RATE = 32000

    def _render(self, text, freq, wpm=20.0, amp=0.5):
        unit = 1.2 / wpm
        samples = []
        ramp = max(1, int(self.RATE * 0.005))

        def tone(seconds):
            count = int(self.RATE * seconds)
            for index in range(count):
                value = amp * math.sin(2 * math.pi * freq * index / self.RATE)
                if index < ramp:
                    value *= index / ramp
                elif index > count - ramp:
                    value *= (count - index) / ramp
                samples.append(value)

        def silence(seconds):
            samples.extend([0.0] * int(self.RATE * seconds))

        silence(0.2)
        words = text.upper().split()
        for w_index, word in enumerate(words):
            if w_index:
                silence(unit * 7)
            for c_index, char in enumerate(word):
                if c_index:
                    silence(unit * 3)
                for e_index, element in enumerate(morse.MORSE_CODE[char]):
                    if e_index:
                        silence(unit)
                    tone(unit * (3 if element == '-' else 1))
        silence(unit * 7 + 0.2)
        return samples

    def _decode(self, text, freq, wpm=20.0):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample.wav'
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self.RATE)
                wav.writeframes(b''.join(
                    int(max(-1.0, min(1.0, value)) * 32767).to_bytes(2, 'little', signed=True)
                    for value in self._render(text, freq, wpm)))
            return morse.decode_wav(path)

    def test_sidetone_is_found_not_assumed(self):
        for freq in (600.0, 700.0, 880.0, 1000.0):
            with self.subTest(freq=freq):
                self.assertEqual(self._decode('DE BR4AA', freq), 'DE BR4AA')

    def test_speed_is_taken_from_the_signal(self):
        for wpm in (12.0, 20.0, 28.0):
            with self.subTest(wpm=wpm):
                self.assertEqual(self._decode('DE BR4AA K', 880.0, wpm), 'DE BR4AA K')

    def test_w_is_not_a(self):
        self.assertEqual(morse.MORSE_CODE['W'], '.--')
        self.assertEqual(morse.MORSE_DECODE['.--'], 'W')
        self.assertEqual(len(morse.MORSE_DECODE), len(morse.MORSE_CODE))
        self.assertEqual(self._decode('W A', 800.0), 'W A')

    def test_lone_trailing_dot_is_not_a_letter(self):
        # 'DE BR4AA' plus a PTT release click a word gap later must not become 'DE BR4AAE'.
        samples = self._render('DE BR4AA', 880.0)
        unit = 1.2 / 20.0
        samples.extend([0.0] * int(self.RATE * unit * 7))
        samples.extend([0.16 * math.sin(2 * math.pi * 880 * i / self.RATE)
                        for i in range(int(self.RATE * unit))])
        samples.extend([0.0] * int(self.RATE * 0.1))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'tail.wav'
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self.RATE)
                wav.writeframes(b''.join(
                    int(max(-1.0, min(1.0, value)) * 32767).to_bytes(2, 'little', signed=True)
                    for value in samples))
            self.assertEqual(morse.decode_wav(path), 'DE BR4AA')

    def test_short_fragment_is_not_reported_as_a_letter(self):
        # A 0.6 s slice of a longer transmission decoded to a bare 'E' and read
        # like a stray letter in the recording list.
        samples = [0.0] * int(self.RATE * 0.3)
        samples.extend([0.5 * math.sin(2 * math.pi * 880 * i / self.RATE)
                        for i in range(int(self.RATE * 0.06))])
        samples.extend([0.0] * int(self.RATE * 0.25))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fragment.wav'
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self.RATE)
                wav.writeframes(b''.join(
                    int(max(-1.0, min(1.0, value)) * 32767).to_bytes(2, 'little', signed=True)
                    for value in samples))
            self.assertEqual(morse.decode_wav(path), '')


if __name__=='__main__':
    unittest.main(verbosity=2)
