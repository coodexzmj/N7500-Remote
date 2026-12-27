"""Bounded live-audio delivery, independent of radio receive and control RPCs."""
import asyncio
import contextlib
import logging
import time
from av import AudioFrame, AudioResampler, CodecContext

LOG = logging.getLogger('n7500.streaming')

RATE=32000
PACKET_BYTES=1280  # 20 ms, 32 kHz / 16 bit / mono


class VoiceEncoder:
    """Stateless G.711 mu-law samples at 16 kHz; browser playback uses a LUT."""
    def __init__(self):
        self.resampler=AudioResampler(format='s16',layout='mono',rate=16000)
        self.codec=CodecContext.create('pcm_mulaw','w')
        self.codec.sample_rate=16000
        self.codec.layout='mono'
        self.codec.format='s16'
        self.codec.open()

    def _encode(self,frames):
        return b''.join(bytes(packet) for frame in frames for packet in self.codec.encode(frame))

    def encode(self,pcm):
        frame=AudioFrame(format='s16',layout='mono',samples=len(pcm)//2)
        frame.sample_rate=RATE
        frame.planes[0].update(pcm)
        return self._encode(self.resampler.resample(frame))

    def finish(self):
        return self._encode(self.resampler.resample(None))+b''.join(bytes(p) for p in self.codec.encode(None))


class AudioSubscriber:
    """Each listener owns a bounded queue; slow listeners cannot stall the radio."""
    QUEUE_PACKETS=30      # 600 ms: absorbs cellular/Funnel stalls; the client jitter buffer trims
    STALE_SECONDS=.9      # never replay a packet the network already made obsolete
    def __init__(self,ws,format='voice'):
        self.ws=ws
        self.format=format
        self.queue=asyncio.Queue(maxsize=self.QUEUE_PACKETS)
        self.dropped=0
        self.task=None

    def start(self):
        self.task=asyncio.create_task(self.run())

    def push(self,payload):
        if self.ws.closed or payload==b'':
            return
        if self.queue.full():
            self.queue.get_nowait()
            self.dropped+=1
        self.queue.put_nowait((time.monotonic(),payload))

    async def run(self):
        try:
            while True:
                queued,payload=await self.queue.get()
                if payload is not None and time.monotonic()-queued>self.STALE_SECONDS:
                    self.dropped+=1
                    continue
                if payload is None:
                    await asyncio.wait_for(
                        self.ws.send_json(dict(type='audio_end')),
                        timeout=2,
                    )
                else:
                    await asyncio.wait_for(
                        self.ws.send_bytes(payload),
                        timeout=2,
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('audio subscriber failed; format=%s dropped=%s', self.format, self.dropped)
            with contextlib.suppress(Exception):
                await self.ws.close(code=1011,message=b'Audio reconnect required')

    async def close(self):
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
