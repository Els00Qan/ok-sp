"""Mute only the audio sessions of one game process via Windows CoreAudio."""
import ctypes
import logging
import os
import uuid

HRESULT=ctypes.c_int32
DWORD=ctypes.c_uint32
BOOL=ctypes.c_int
_FUNCTYPE=getattr(ctypes,'WINFUNCTYPE',ctypes.CFUNCTYPE)
CLSCTX_ALL=23
DEVICE_STATE_ACTIVE=1
eRender=0
COINIT_APARTMENTTHREADED=0x2
RPC_E_CHANGED_MODE=ctypes.c_int32(0x80010106).value


class GUID(ctypes.Structure):
    _fields_=[('Data1',ctypes.c_uint32),('Data2',ctypes.c_uint16),
              ('Data3',ctypes.c_uint16),('Data4',ctypes.c_ubyte*8)]


def _guid(text):
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_MMDeviceEnumerator=_guid('{BCDE0395-E52F-467C-8E3D-C4579291692E}')
IID_IMMDeviceEnumerator=_guid('{A95664D2-9614-4F35-A746-DE8DB63617E6}')
IID_IAudioSessionManager2=_guid('{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}')
IID_IAudioSessionControl2=_guid('{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}')
IID_ISimpleAudioVolume=_guid('{87CE5498-68D6-44E5-9215-6DA47EF883D8}')


def _check(hr):
    if hr<0:
        raise OSError('CoreAudio HRESULT 0x%08X'%(hr&0xffffffff))


def _com_call(ptr,index,restype,argtypes=(),args=()):
    vtable=ctypes.cast(ctypes.c_void_p(ptr),ctypes.POINTER(ctypes.c_void_p))[0]
    address=ctypes.cast(ctypes.c_void_p(vtable),ctypes.POINTER(ctypes.c_void_p))[index]
    return _FUNCTYPE(restype,ctypes.c_void_p,*argtypes)(address)(ptr,*args)


def _release(ptr):
    if not ptr:return
    try:_com_call(ptr,2,ctypes.c_ulong)
    except Exception:pass


def _query_interface(ptr,iid):
    out=ctypes.c_void_p()
    hr=_com_call(ptr,0,HRESULT,(ctypes.POINTER(GUID),ctypes.POINTER(ctypes.c_void_p)),
                 (ctypes.byref(iid),ctypes.byref(out)))
    _check(hr)
    return out.value


class _Session:
    __slots__=('pid','key','_volume')

    def __init__(self,pid,key,volume):
        self.pid=pid
        self.key=key
        self._volume=volume

    @property
    def muted(self):
        value=BOOL()
        hr=_com_call(self._volume,6,HRESULT,(ctypes.POINTER(BOOL),),(ctypes.byref(value),))
        _check(hr)
        return bool(value.value)

    def set_mute(self,mute):
        hr=_com_call(self._volume,5,HRESULT,(BOOL,ctypes.c_void_p),
                     (BOOL(bool(mute)),None))
        _check(hr)

    def release(self):
        ptr,self._volume=self._volume,None
        _release(ptr)


class _CoreAudio:
    def __init__(self):
        self._ole32=None
        self._uninit=False
        self._ready=False

    def _ensure(self):
        if self._ready:return
        if os.name!='nt':raise OSError('CoreAudio 仅支持 Windows')
        ole32=ctypes.WinDLL('ole32',use_last_error=True)
        ole32.CoInitializeEx.argtypes=(ctypes.c_void_p,DWORD)
        ole32.CoInitializeEx.restype=HRESULT
        ole32.CoUninitialize.argtypes=()
        ole32.CoUninitialize.restype=None
        ole32.CoCreateInstance.argtypes=(ctypes.POINTER(GUID),ctypes.c_void_p,DWORD,
                                         ctypes.POINTER(GUID),ctypes.POINTER(ctypes.c_void_p))
        ole32.CoCreateInstance.restype=HRESULT
        ole32.CoTaskMemFree.argtypes=(ctypes.c_void_p,)
        ole32.CoTaskMemFree.restype=None
        hr=ole32.CoInitializeEx(None,COINIT_APARTMENTTHREADED)
        if hr>=0:
            self._uninit=True
        elif hr!=RPC_E_CHANGED_MODE:
            _check(hr)
        self._ole32=ole32
        self._ready=True

    def _create_enumerator(self):
        out=ctypes.c_void_p()
        hr=self._ole32.CoCreateInstance(ctypes.byref(CLSID_MMDeviceEnumerator),None,
                                        CLSCTX_ALL,ctypes.byref(IID_IMMDeviceEnumerator),
                                        ctypes.byref(out))
        _check(hr)
        return out.value

    def _endpoints(self,enumerator):
        out=ctypes.c_void_p()
        hr=_com_call(enumerator,3,HRESULT,(ctypes.c_int,DWORD,ctypes.POINTER(ctypes.c_void_p)),
                     (eRender,DEVICE_STATE_ACTIVE,ctypes.byref(out)))
        _check(hr)
        return out.value

    def _item(self,collection,index):
        out=ctypes.c_void_p()
        hr=_com_call(collection,4,HRESULT,(ctypes.c_uint,ctypes.POINTER(ctypes.c_void_p)),
                     (index,ctypes.byref(out)))
        _check(hr)
        return out.value

    def _manager(self,device):
        out=ctypes.c_void_p()
        hr=_com_call(device,3,HRESULT,
                     (ctypes.POINTER(GUID),DWORD,ctypes.c_void_p,ctypes.POINTER(ctypes.c_void_p)),
                     (ctypes.byref(IID_IAudioSessionManager2),CLSCTX_ALL,None,ctypes.byref(out)))
        _check(hr)
        return out.value

    def _session_enum(self,manager):
        out=ctypes.c_void_p()
        hr=_com_call(manager,5,HRESULT,(ctypes.POINTER(ctypes.c_void_p),),(ctypes.byref(out),))
        _check(hr)
        return out.value

    def _count(self,enumerable):
        count=ctypes.c_int()
        hr=_com_call(enumerable,3,HRESULT,(ctypes.POINTER(ctypes.c_int),),(ctypes.byref(count),))
        _check(hr)
        return count.value

    def _session_string(self,control,index):
        out=ctypes.c_void_p()
        hr=_com_call(control,index,HRESULT,(ctypes.POINTER(ctypes.c_void_p),),(ctypes.byref(out),))
        if hr<0 or not out.value:return ''
        try:return ctypes.wstring_at(out.value)
        finally:self._ole32.CoTaskMemFree(out.value)

    def _collect(self,session_enum,index,pid,result):
        control=control2=volume=None
        try:
            out=ctypes.c_void_p()
            hr=_com_call(session_enum,4,HRESULT,(ctypes.c_int,ctypes.POINTER(ctypes.c_void_p)),
                         (index,ctypes.byref(out)))
            _check(hr)
            control=out.value
            control2=_query_interface(control,IID_IAudioSessionControl2)
            process=DWORD()
            hr=_com_call(control2,14,HRESULT,(ctypes.POINTER(DWORD),),(ctypes.byref(process),))
            _check(hr)
            if process.value!=pid:return
            key=self._session_string(control2,13) or self._session_string(control2,12) or '#%d'%index
            volume=_query_interface(control2,IID_ISimpleAudioVolume)
            result.append(_Session(pid,key,volume))
            volume=None
        finally:
            _release(volume)
            _release(control2)
            _release(control)

    def sessions(self,pid):
        if os.name!='nt' or not pid:return []
        self._ensure()
        result=[]
        enumerator=collection=None
        try:
            enumerator=self._create_enumerator()
            collection=self._endpoints(enumerator)
            for i in range(self._count(collection)):
                device=manager=sessions=None
                try:
                    device=self._item(collection,i)
                    manager=self._manager(device)
                    sessions=self._session_enum(manager)
                    for j in range(self._count(sessions)):
                        self._collect(sessions,j,pid,result)
                finally:
                    _release(sessions)
                    _release(manager)
                    _release(device)
        except Exception:
            for session in result:session.release()
            raise
        finally:
            _release(collection)
            _release(enumerator)
        return result

    def close(self):
        try:
            if self._uninit and self._ole32 is not None:
                self._ole32.CoUninitialize()
        finally:
            self._uninit=False
            self._ole32=None
            self._ready=False


class GameMute:
    def __init__(self,backend=None):
        self._backend=backend if backend is not None else _CoreAudio()
        self._pid=0
        self._active=False
        self._closed=False
        self._managed={}
        self._already=set()
        self._cancelled=set()

    def _release_session(self,session):
        try:session.release()
        except Exception:logging.debug('释放音频会话失败',exc_info=True)

    def _restore(self):
        managed,self._managed=self._managed,{}
        for session in managed.values():
            try:
                if session.muted:
                    session.set_mute(False)
            except Exception:logging.debug('恢复音频会话失败',exc_info=True)
            finally:self._release_session(session)
        self._already.clear()
        self._cancelled.clear()

    def _apply(self,pid,sessions):
        for session in sessions:
            keep=False
            try:
                if getattr(session,'pid',None)!=pid:continue
                key=(pid,getattr(session,'key',''))
                if key in self._cancelled or key in self._already:continue
                if key in self._managed:
                    if not session.muted:
                        old=self._managed.pop(key)
                        self._release_session(old)
                        self._cancelled.add(key)
                    else:
                        old=self._managed[key]
                        self._managed[key]=session
                        keep=True
                        self._release_session(old)
                    continue
                if session.muted:
                    self._already.add(key)
                else:
                    session.set_mute(True)
                    self._managed[key]=session
                    keep=True
            except Exception:logging.debug('静音音频会话失败',exc_info=True)
            finally:
                if not keep:self._release_session(session)

    def tick(self,pid,mute):
        if self._closed:return
        try:
            pid=int(pid) if not isinstance(pid,bool) else 0
        except (TypeError,ValueError):pid=0
        if pid<0:pid=0
        mute=bool(mute) and pid>0
        if not mute:
            try:self._restore()
            finally:
                self._pid=0
                self._active=False
            return
        if pid!=self._pid or not self._active:
            self._restore()
            self._pid=pid
            self._active=True
        try:
            sessions=self._backend.sessions(pid)
        except Exception:
            logging.debug('枚举音频会话失败',exc_info=True)
            return
        try:self._apply(pid,sessions)
        except Exception:logging.debug('处理音频会话失败',exc_info=True)

    def close(self):
        if self._closed:return
        try:self._restore()
        finally:
            self._pid=0
            self._active=False
            self._closed=True
            try:self._backend.close()
            except Exception:logging.debug('关闭音频后端失败',exc_info=True)
