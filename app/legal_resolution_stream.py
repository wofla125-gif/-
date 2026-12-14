"""Bounded, request-owned transient NDJSON progress; no job or dossier storage."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from queue import Queue, Empty, Full
from threading import BoundedSemaphore, Event

from fastapi.responses import StreamingResponse
from .geometry import GeometryError
from .vworld import ProviderError
from .legal_resolution_service import resolve, ResolutionCancelled

# Hold a slot until a provider call returns, even when its consumer disconnects.
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix='legal-query')
_SLOTS = BoundedSemaphore(4)


def stream_response(store, collector, project_id, data):
    project = store.get(project_id)
    if project['revision'] != data.expected_revision:
        raise GeometryError('REVISION', '대지 입력이 변경됐습니다. 현재 선택으로 다시 조회하세요.', 409)
    if not _SLOTS.acquire(blocking=False):
        raise GeometryError('LEGAL_QUERY_BUSY', '진행 중인 법규 조회가 있습니다. 잠시 뒤 다시 조회하세요.', 503)
    queue = Queue(maxsize=16)
    cancelled = Event()

    def send(event):
        while not cancelled.is_set():
            try:
                queue.put(event, timeout=.1)
                return
            except Full:
                pass
        raise ResolutionCancelled()

    def run():
        try:
            result = resolve(store, collector, project_id, data,
                progress=lambda event:send({'type':'progress', **event}), cancelled=cancelled.is_set)
            if not cancelled.is_set():
                send({'type':'result', 'data':result})
        except ResolutionCancelled:
            pass
        except (GeometryError, ProviderError) as exc:
            if not cancelled.is_set():
                send({'type':'error', 'code':exc.code, 'message':exc.message})
        except Exception:
            # Provider exceptions can include request headers/credentials.
            if not cancelled.is_set():
                send({'type':'error', 'code':'LEGAL_QUERY_FAILED',
                      'message':'법규 조회를 완료하지 못했습니다. 다시 조회하세요.'})
        finally:
            _SLOTS.release()

    try:
        future = _POOL.submit(run)
    except Exception:
        _SLOTS.release()
        raise

    def disconnect():
        cancelled.set()
        # Also used when sending headers fails before the iterator starts.
        while True:
            try:
                queue.get_nowait()
            except Empty:
                break

    class OwnedStreamingResponse(StreamingResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                disconnect()

    async def events():
        try:
            while True:
                try:
                    event = queue.get_nowait()
                except Empty:
                    if future.done():
                        break
                    await asyncio.sleep(.05)
                    continue
                yield json.dumps(event, ensure_ascii=False, separators=(',', ':'))+'\n'
                if event['type'] in ('result', 'error'):
                    break
        finally:
            disconnect()

    return OwnedStreamingResponse(events(), media_type='application/x-ndjson',
                             headers={'X-Accel-Buffering':'no', 'Cache-Control':'no-store'})
