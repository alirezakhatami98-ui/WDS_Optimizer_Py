from __future__ import annotations
import os,sys,pytest
from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_discovery import TPM_CAP_HANDLES,TPM_ST_NO_SESSIONS
from wds_optimizer.algorithm_api.sandbox.service_win32_tpm_nv_tbs import *
def resp(handles=(),more=False,rc=0):
 b=b"" if rc else bytes([int(more)])+TPM_CAP_HANDLES.to_bytes(4,"big")+len(handles).to_bytes(4,"big")+b"".join(x.to_bytes(4,"big") for x in handles); n=10+len(b)
 return TPM_ST_NO_SESSIONS.to_bytes(2,"big")+n.to_bytes(4,"big")+rc.to_bytes(4,"big")+b
class Fake:
 def __init__(self,create=(0,123),submit=None,close=0,fail=False,close_fail=False):
  self.create=create; self.submit=submit or (0,resp(),len(resp())); self.close=close; self.fail=fail; self.close_fail=close_fail; self.calls=[]
 def create_tpm20_context(self): self.calls.append("create"); return self.create
 def submit_command(self,h,c,n):
  self.calls.append(("submit",h,c,n))
  if self.fail: raise OSError()
  return self.submit
 def close_context(self,h):
  self.calls.append(("close",h))
  if self.close_fail: raise OSError()
  return self.close
def test_success_and_close():
 r=resp((0x01000001,)); a=Fake(submit=(0,r,len(r))); x=discover_nv_handles_via_tbs(a)
 assert x.status=="TPM_NV_HANDLES_DISCOVERED" and x.discovery.handles==(0x01000001,)
 assert a.calls[-1]==("close",123) and a.calls[1][3]==MAX_TBS_RESPONSE_BYTES
def test_transport_failure_separate():
 x=discover_nv_handles_via_tbs(Fake(submit=(0x80284006,b"bad",3)))
 assert x.reason=="tbs_submit_rejected" and x.discovery is None
def test_insufficient_buffer_no_retry():
 a=Fake(submit=(TBS_E_INSUFFICIENT_BUFFER,b"",2048)); x=discover_nv_handles_via_tbs(a)
 assert x.reason=="response_buffer_insufficient" and sum(isinstance(c,tuple) and c[0]=="submit" for c in a.calls)==1
def test_oversized_response():
 assert discover_nv_handles_via_tbs(Fake(submit=(0,b"",1025))).reason=="response_exceeds_fixed_buffer"
def test_size_mismatch():
 assert discover_nv_handles_via_tbs(Fake(submit=(0,resp(),99))).reason=="response_buffer_length_mismatch"
def test_tpm_error_not_success():
 assert discover_nv_handles_via_tbs(Fake(submit=(0,resp(rc=0x101),10))).reason=="malformed_or_tpm_error_response"
def test_more_data_incomplete():
 r=resp((0x01000001,),True); x=discover_nv_handles_via_tbs(Fake(submit=(0,r,len(r))))
 assert x.discovery is not None and not x.discovery.complete
def test_create_failure_no_submit():
 a=Fake(create=(0x80284010,0)); assert discover_nv_handles_via_tbs(a).reason=="context_create_rejected" and a.calls==["create"]
def test_missing_context():
 a=Fake(create=(0,0)); assert discover_nv_handles_via_tbs(a).reason=="context_handle_missing"
def test_submit_exception_closes():
 a=Fake(fail=True); assert discover_nv_handles_via_tbs(a).reason=="tbs_submit_call_failed" and a.calls[-1]==("close",123)
def test_close_failure_discards():
 r=resp((0x01000001,)); a=Fake(submit=(0,r,len(r)),close=0x80284004); x=discover_nv_handles_via_tbs(a)
 assert x.discovery is None and x.reason=="context_close_rejected"
def test_close_exception_discards():
 a=Fake(close_fail=True); x=discover_nv_handles_via_tbs(a)
 assert x.discovery is None and x.reason=="context_close_call_failed"
def test_windows_guard():
 if os.name=="nt": pytest.skip("non-Windows")
 with pytest.raises(OSError): WindowsTbsNvDiscoveryApi()
@pytest.mark.skipif(sys.platform!="win32",reason="Windows only")
@pytest.mark.skipif(os.environ.get("WDS_RUN_WINDOWS_TBS_NV_DISCOVERY")!="1",reason="explicit opt-in")
def test_native_probe():
 x=discover_nv_handles_via_tbs(WindowsTbsNvDiscoveryApi())
 assert x.status in {"TPM_NV_HANDLES_DISCOVERED","UNAVAILABLE"}
