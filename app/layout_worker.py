"""Separate local worker process. Durable lease and fencing survive browser/API exit."""
import argparse
import asyncio
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from uuid import uuid4

from .worker_store import WorkerStore, POLICY, TERMINAL
from .layout_search import SearchStep
from .geometry import GeometryError
from .store import ConflictError


def constrain_memory():
    if os.name!='nt':
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(POLICY['max_worker_memory_mb']*1024**2,)*2)
        return None
    import ctypes
    from ctypes import wintypes as w
    class Basic(ctypes.Structure):
        _fields_=[('PerProcessUserTimeLimit',ctypes.c_longlong),('PerJobUserTimeLimit',ctypes.c_longlong),('LimitFlags',w.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',w.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
    class Io(ctypes.Structure):_fields_=[(n,ctypes.c_ulonglong) for n in ['ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount']]
    class Extended(ctypes.Structure):_fields_=[('BasicLimitInformation',Basic),('IoInfo',Io),('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.CreateJobObjectW.restype=w.HANDLE;k.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR]
    k.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD]
    k.GetCurrentProcess.restype=w.HANDLE;k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
    handle=k.CreateJobObjectW(None,None);limits=Extended();limits.BasicLimitInformation.LimitFlags=0x100 # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.ProcessMemoryLimit=POLICY['max_worker_memory_mb']*1024**2
    if not handle or not k.SetInformationJobObject(handle,9,ctypes.byref(limits),ctypes.sizeof(limits)) or not k.AssignProcessToJobObject(handle,k.GetCurrentProcess()):
        raise OSError('Worker memory limit unavailable')
    return handle # Keep open for process lifetime; do not use KILL_ON_JOB_CLOSE.


def run_worker(db_path,run_id):
    store=WorkerStore(Path(db_path));pid=store.claim_job(run_id,str(uuid4()))
    if not pid:return
    try:memory_handle=constrain_memory()
    except OSError:
        store.worker_stop('MEMORY_LIMIT_UNAVAILABLE');return
    stopped=threading.Event();chunk_started=[None]
    def monitor():
        while not stopped.wait(POLICY['heartbeat_seconds']):
            try:
                if not store.heartbeat():os._exit(0)
                if chunk_started[0] and time.monotonic()-chunk_started[0]>POLICY['max_chunk_seconds']:
                    store.worker_stop('CHUNK_TIME_LIMIT');os._exit(0)
            except sqlite3.Error:os._exit(2)
    thread=threading.Thread(target=monitor,daemon=True);thread.start()
    try:
        while True:
            reason=store.resource_reason(run_id)
            if reason:store.worker_stop(reason);break
            run=store._read_search(pid,run_id)
            from .layout_search import public_run
            run=public_run(run,store.get(pid))
            if not run['is_current']:store.worker_stop('STALE_SEARCH_INPUT');break
            if run['state']['status'] in TERMINAL:store.worker_stop(run['state']['status'],True);break
            chunk_started[0]=time.monotonic()
            result=store.step_search(pid,run_id,SearchStep(expected_run_revision=run['revision'],attempts=POLICY['attempts_per_chunk']))
            chunk_started[0]=None;store.worker_progress()
            if result['state']['status'] in TERMINAL:store.worker_stop(result['state']['status'],True);break
            # Scheduling yield, not a success or candidate limit.
            if stopped.wait(.15):break
    except (GeometryError,ConflictError) as exc:
        store.worker_stop(getattr(exc,'code','REVISION_CONFLICT'))
    except (sqlite3.Error,OSError,MemoryError):
        try:store.worker_stop('STORAGE_OR_RESOURCE_ERROR')
        except sqlite3.Error:pass # Last transaction survives. Lease expiry permits recovery after storage repair.
    finally:stopped.set();thread.join(timeout=3)


def launch_worker(path,run_id):
    options={'cwd':str(Path(__file__).resolve().parents[1]),'stdin':subprocess.DEVNULL,'stdout':subprocess.DEVNULL,'stderr':subprocess.DEVNULL}
    if os.name=='nt':options['creationflags']=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
    else:options['start_new_session']=True
    # The calculation has no provider credentials and needs no network calls.
    env=os.environ.copy()
    for k in ['VWORLD_API_KEY','LAW_API_OC','KOREAN_LAW_MCP_API_KEY','OPENAI_API_KEY','SITE_AI_ENABLED','SITE_AI_MODEL','SITE_AI_REASONING']:env.pop(k,None)
    for k in ['OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:env[k]='1'
    return subprocess.Popen([sys.executable,'-m','app.layout_worker','--db',str(Path(path).resolve()),'--run',run_id],env=env,**options)


async def supervise(store):
    children={};last_launch={}
    try:
        while True:
            for rid,proc in list(children.items()):
                if proc.poll() is not None:children.pop(rid)
            try:
                for rid in store.runnable_jobs():
                    if rid in children or time.monotonic()-last_launch.get(rid,-100)<POLICY['lease_seconds']:continue
                    # Never exceed one live supervised process; DB lease also fences other API instances.
                    if children:break
                    last_launch[rid]=time.monotonic()
                    children[rid]=launch_worker(store.path,rid)
            except (sqlite3.Error,OSError):pass
            await asyncio.sleep(1)
    finally:
        # Deliberately leave detached workers alive. Pause/cancel is a durable explicit operation.
        for proc in children.values():proc.poll()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--run',required=True)
    args=parser.parse_args();run_worker(args.db,args.run)
