"""Opt-in, read-only TPM NV-handle discovery over Windows TBS."""
from __future__ import annotations
import ctypes, os, threading
from dataclasses import dataclass
from .service_win32_tpm_nv_discovery import NvHandleDiscovery,TpmCommandError,TpmWireError,build_get_capability_nv_handles_command,parse_get_capability_nv_handles_response
TBS_SUCCESS=0
TBS_E_INSUFFICIENT_BUFFER=0x80284005
MAX_TBS_RESPONSE_BYTES=1024
@dataclass(frozen=True,slots=True)
class TbsNvDiscoveryResult:
    status:str
    discovery:NvHandleDiscovery|None
    tbs_submit_result:int|None
    response_size:int|None
    context_create_result:int|None
    context_close_result:int|None
    reason:str
def _u32(v,n):
    if type(v) is not int or not 0<=v<=0xffffffff: raise ValueError(n)
    return v
def discover_nv_handles_via_tbs(api):
    try:
        cr,h=api.create_tpm20_context(); cr=_u32(cr,"create")
        if type(h) is not int or h<0: raise ValueError("handle")
    except Exception: return TbsNvDiscoveryResult("UNAVAILABLE",None,None,None,None,None,"context_create_call_failed")
    if cr!=0: return TbsNvDiscoveryResult("UNAVAILABLE",None,None,None,cr,None,"context_create_rejected")
    if h==0: return TbsNvDiscoveryResult("UNAVAILABLE",None,None,None,cr,None,"context_handle_missing")
    sr=rs=None; found=None; reason="submission_failed"
    try:
        sr,data,rs=api.submit_command(h,build_get_capability_nv_handles_command(),MAX_TBS_RESPONSE_BYTES)
        sr=_u32(sr,"submit"); rs=_u32(rs,"response size")
        if sr!=0: reason="response_buffer_insufficient" if sr==TBS_E_INSUFFICIENT_BUFFER else "tbs_submit_rejected"
        elif rs>MAX_TBS_RESPONSE_BYTES: reason="response_exceeds_fixed_buffer"
        elif not isinstance(data,bytes) or len(data)!=rs: reason="response_buffer_length_mismatch"
        else:
            try: found=parse_get_capability_nv_handles_response(data)
            except (TpmWireError,TpmCommandError): reason="malformed_or_tpm_error_response"
            else: reason="read_only_nv_handle_query_succeeded"
    except Exception: reason="tbs_submit_call_failed"
    try: close=_u32(api.close_context(h),"close")
    except Exception: return TbsNvDiscoveryResult("UNAVAILABLE",None,sr,rs,cr,None,"context_close_call_failed")
    if close!=0: return TbsNvDiscoveryResult("UNAVAILABLE",None,sr,rs,cr,close,"context_close_rejected")
    if found is None: return TbsNvDiscoveryResult("UNAVAILABLE",None,sr,rs,cr,close,reason)
    return TbsNvDiscoveryResult("TPM_NV_HANDLES_DISCOVERED",found,sr,rs,cr,close,reason)
class _Params2(ctypes.Structure):
    _fields_=[("version",ctypes.c_uint32),("flags",ctypes.c_uint32)]
class WindowsTbsNvDiscoveryApi:
    def __init__(self):
        if os.name!="nt": raise OSError("Windows only")
        self._dll=ctypes.WinDLL("tbs.dll",use_last_error=True); self._tid=threading.get_native_id()
        d=self._dll
        d.Tbsi_Context_Create.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_void_p)]; d.Tbsi_Context_Create.restype=ctypes.c_uint32
        d.Tbsip_Submit_Command.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.POINTER(ctypes.c_ubyte),ctypes.c_uint32,ctypes.POINTER(ctypes.c_ubyte),ctypes.POINTER(ctypes.c_uint32)]
        d.Tbsip_Submit_Command.restype=ctypes.c_uint32
        d.Tbsip_Context_Close.argtypes=[ctypes.c_void_p]; d.Tbsip_Context_Close.restype=ctypes.c_uint32
    def _check(self):
        if threading.get_native_id()!=self._tid: raise RuntimeError("TBS thread-affinity violation")
    def create_tpm20_context(self):
        self._check(); p=_Params2(2,4); h=ctypes.c_void_p()
        return int(self._dll.Tbsi_Context_Create(ctypes.byref(p),ctypes.byref(h))),int(h.value or 0)
    def submit_command(self,h,command,response_capacity):
        self._check()
        if type(h) is not int or h<=0 or not isinstance(command,bytes) or not command or len(command)>4096: raise ValueError("invalid command/context")
        if type(response_capacity) is not int or not 1<=response_capacity<=MAX_TBS_RESPONSE_BYTES: raise ValueError("invalid response bound")
        inp=(ctypes.c_ubyte*len(command)).from_buffer_copy(command); out=(ctypes.c_ubyte*response_capacity)(); n=ctypes.c_uint32(response_capacity)
        rc=int(self._dll.Tbsip_Submit_Command(ctypes.c_void_p(h),0,200,inp,len(command),out,ctypes.byref(n)))
        size=int(n.value)
        if rc!=0 or size>response_capacity: return rc,b"",size
        return rc,bytes(out[:size]),size
    def close_context(self,h):
        self._check()
        if type(h) is not int or h<=0: raise ValueError("invalid context")
        return int(self._dll.Tbsip_Context_Close(ctypes.c_void_p(h)))
__all__=["MAX_TBS_RESPONSE_BYTES","TBS_E_INSUFFICIENT_BUFFER","TBS_SUCCESS","TbsNvDiscoveryResult","WindowsTbsNvDiscoveryApi","discover_nv_handles_via_tbs"]
