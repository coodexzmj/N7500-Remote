"""Isolated CPU worker for tail-signal decoding and live burst analysis.

The N1 box runs the live-audio event loop and web UI in one Python process.
Heavy numpy analysis inside that process competes for the GIL and makes live
RX audio stutter, so every analysis job runs in a persistent single-threaded
child process instead.

Protocol (binary pipe):
  parent -> child: one JSON header line per job, optionally followed by
                   ``bytes`` raw payload bytes (for PCM jobs).
  child  -> parent: one JSON response line per job.
"""
import contextlib
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import Future

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, 'analysis_process.py')
THREAD_VARS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS',
               'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')


def _child_env():
    env = dict(os.environ)
    for key in THREAD_VARS:
        env[key] = '1'
    env['PYTHONUNBUFFERED'] = '1'
    return env


class AnalysisProcess:
    """Persistent single child process; jobs run one at a time inside it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._proc = None
        self._next_id = 0
        self._pending = {}
        self._closed = False

    def _fail_pending(self, reason):
        for key, future in list(self._pending.items()):
            self._pending.pop(key, None)
            if not future.done():
                future.set_exception(RuntimeError(reason))

    def _ensure(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc
        self._fail_pending('tail analysis worker restarted')
        proc = subprocess.Popen(
            [sys.executable, '-u', SCRIPT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None, env=_child_env(), cwd=HERE,
        )
        self._proc = proc
        threading.Thread(target=self._read_loop, args=(proc,),
                         name='n7500-analysis-reader', daemon=True).start()
        return proc

    def _read_loop(self, proc):
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line.decode('utf-8'))
                except ValueError:
                    continue
                future = self._pending.pop(msg.get('id'), None)
                if future is None or future.done():
                    continue
                if msg.get('ok'):
                    future.set_result(msg.get('result'))
                else:
                    future.set_exception(RuntimeError(msg.get('error') or '分析失败'))
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                self._fail_pending('tail analysis worker exited')

    def submit(self, payload, blob=None):
        if self._closed:
            raise RuntimeError('tail analysis worker closed')
        with self._write_lock:
            with self._lock:
                proc = self._ensure()
                self._next_id += 1
                job_id = self._next_id
                future = Future()
                self._pending[job_id] = future
                header = (json.dumps(dict(payload, id=job_id), ensure_ascii=False) + '\n').encode('utf-8')
            try:
                proc.stdin.write(header)
                if blob:
                    proc.stdin.write(blob)
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                with self._lock:
                    self._pending.pop(job_id, None)
                    if self._proc is proc:
                        self._proc = None
                raise RuntimeError('tail analysis worker write failed: %s' % exc)
        return future

    def analyze_tail(self, path):
        return self.submit(dict(op='tail', path=str(path))).result(timeout=60)

    def analyze_pcm(self, pcm, source=None, rate=32000):
        pcm = bytes(pcm)
        payload = dict(op='pcm', bytes=len(pcm), source=source, rate=rate)
        return self.submit(payload, pcm).result()

    def close(self):
        with self._lock:
            self._closed = True
            proc = self._proc
            self._proc = None
            self._fail_pending('tail analysis worker closed')
        if proc is None:
            return
        with contextlib.suppress(OSError):
            proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        with contextlib.suppress(OSError):
            proc.stdout.close()


def _read_exact(stream, count):
    chunks = []
    remaining = count
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError('analysis worker stdin closed mid-job')
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)


def _serve():
    import audio
    from signal_monitor import analyze_pcm, analyze_tail_pcm, TAIL_ANALYSIS_SECONDS
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        raw = stdin.readline()
        if not raw:
            break
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw.decode('utf-8'))
        except ValueError:
            continue
        job_id = req.get('id')
        try:
            op = req.get('op')
            if op == 'tail':
                pcm = audio.recording_tail_pcm(req['path'], TAIL_ANALYSIS_SECONDS)
                result = analyze_tail_pcm(pcm, TAIL_ANALYSIS_SECONDS)
            elif op == 'pcm':
                pcm = _read_exact(stdin, int(req.get('bytes') or 0))
                result = analyze_pcm(pcm, req.get('source'), req.get('rate', 32000))
            else:
                raise ValueError('unknown analysis op')
            resp = dict(id=job_id, ok=True, result=result)
        except Exception as exc:
            resp = dict(id=job_id, ok=False, error='%s: %s' % (type(exc).__name__, exc))
        stdout.write((json.dumps(resp, ensure_ascii=False, default=str) + '\n').encode('utf-8'))
        stdout.flush()


if __name__ == '__main__':
    for _var in THREAD_VARS:
        os.environ.setdefault(_var, '1')
    _serve()
