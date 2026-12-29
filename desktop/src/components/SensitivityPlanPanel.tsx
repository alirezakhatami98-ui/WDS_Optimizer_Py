import {useEffect,useMemo,useRef,useState} from "react";
import {sendAdapterMessage,subscribeAdapter} from "../services/pythonBridge";
import {useAppState} from "../state/AppState";
import {buildSensitivityValidationPayload,formatSensitivityValues} from "./sensitivityPlan.mjs";
import "./SensitivityPlanPanel.css";
type Parameter={key:string;label:string;kind:"int"|"float"|"bool"|"choice"|"str";algorithm:string|null;default_values:Array<string|number|boolean>;min?:number;max?:number;step?:number;unit?:string;choices?:Array<string|number|boolean>};
type Catalogue={contract_version:number;catalogue_revision:string;algorithms:Array<{id:string;display_name:string;api_version:number}>;parameters:Parameter[];limits:{max_plan_rows:number;max_values_per_row:number;runs_per_point:{min:number;max:number};experiment_seed:{min:number;max:number}}};
type PlanRow={row_id:string;parameter:string;enabled:boolean;valuesText:string};
type Pending={id:string;operation:"sensitivity_catalogue"|"sensitivity_plan_validation"};
function isRecord(v:unknown):v is Record<string,unknown>{return typeof v==="object"&&v!==null&&!Array.isArray(v);}
function parseCatalogue(v:unknown):Catalogue|null{if(!isRecord(v)||v.contract_version!==1||typeof v.catalogue_revision!=="string"||!Array.isArray(v.algorithms)||!Array.isArray(v.parameters)||!isRecord(v.limits))return null;return v as unknown as Catalogue;}
function makeRow(p:Parameter):PlanRow{return{row_id:crypto.randomUUID(),parameter:p.key,enabled:true,valuesText:formatSensitivityValues(p.default_values)};}
export default function SensitivityPlanPanel(){
 const{state}=useAppState(),connected=state.engine.status==="connected",optimizationBusy=["accepted","running","cancelling"].includes(state.optimization.status);
 const[catalogue,setCatalogue]=useState<Catalogue|null>(null),[selectedAlgorithms,setSelectedAlgorithms]=useState<string[]>([]),[rows,setRows]=useState<PlanRow[]>([]);
 const[nRuns,setNRuns]=useState("1"),[seed,setSeed]=useState("1"),[catalogueStatus,setCatalogueStatus]=useState<"idle"|"loading"|"ready"|"error">("idle");
 const[busy,setBusy]=useState<"catalogue"|"validate"|null>(null),[validation,setValidation]=useState<{enabled_row_count:number;total_points:number;estimated_optimizer_runs:number}|null>(null);
 const[error,setError]=useState<string|null>(null),[notice,setNotice]=useState<string|null>(null),pending=useRef<Pending|null>(null);
 const trusted=useMemo(()=>new Set(state.algorithmManagerCatalog.filter(item=>item.kind==="builtin"?item.status==="builtin"&&item.selectable:item.status==="trusted"&&item.trusted&&item.selectable&&!!item.sha256&&item.sha256===item.current_sha256).map(item=>item.id)),[state.algorithmManagerCatalog]);
 const trustedRef=useRef(trusted),selectedRef=useRef(state.config.selectedAlgorithms);trustedRef.current=trusted;selectedRef.current=state.config.selectedAlgorithms;
 useEffect(()=>{
  if(!connected){pending.current=null;setBusy(null);setCatalogue(null);setRows([]);setSelectedAlgorithms([]);setCatalogueStatus("idle");setValidation(null);return;}
  let active=true,stop:(()=>void)|null=null;
  void subscribeAdapter(message=>{
   if(!active||!pending.current||message.request_id!==pending.current.id)return;
   const operation=pending.current.operation;
   if(message.type==="result"&&message.payload.operation===operation){
    pending.current=null;setBusy(null);setError(null);
    if(operation==="sensitivity_catalogue"){
     const next=parseCatalogue(message.payload);if(!next){setCatalogueStatus("error");setError("Python returned an invalid sensitivity catalogue.");return;}
     setCatalogue(next);setCatalogueStatus("ready");const ids=next.algorithms.map(x=>x.id);
     const initial=selectedRef.current.filter(id=>ids.includes(id)&&trustedRef.current.has(id));
     setSelectedAlgorithms(initial.length?initial:ids.filter(id=>trustedRef.current.has(id)).slice(0,1));setRows([]);setNotice("Authoritative parameter catalogue loaded from Python.");
    }else{
     const p=message.payload;if(p.validated!==true||typeof p.total_points!=="number"||typeof p.estimated_optimizer_runs!=="number"||typeof p.enabled_row_count!=="number"){setError("Python returned an invalid plan-validation response.");return;}
     setValidation({enabled_row_count:p.enabled_row_count,total_points:p.total_points,estimated_optimizer_runs:p.estimated_optimizer_runs});setNotice("Plan validated by Python. No optimization runs were started.");
    }
   }else if(message.type==="error"){pending.current=null;setBusy(null);if(operation==="sensitivity_catalogue")setCatalogueStatus("error");setValidation(null);setError(String(message.payload.message??"Sensitivity request failed."));setNotice(null);}
  }).then(fn=>{if(active)stop=fn;else fn();}).catch(reason=>{if(active)setError(reason instanceof Error?reason.message:"Could not subscribe to sensitivity events.");});
  return()=>{active=false;stop?.();};
 },[connected,reloadToken]);
 useEffect(()=>{
  if(!connected)return;
  let active=true,stop:(()=>void)|null=null;
  void subscribeAdapter(message=>{
   if(!active||!pending.current||message.request_id!==pending.current.id)return;
   const operation=pending.current.operation;
   if(message.type==="result"&&message.payload.operation===operation){
    pending.current=null;setBusy(null);setError(null);
    if(operation==="sensitivity_catalogue"){
     const next=parseCatalogue(message.payload);if(!next){setCatalogueStatus("error");setError("Python returned an invalid sensitivity catalogue.");return;}
     setCatalogue(next);setCatalogueStatus("ready");const ids=next.algorithms.map(x=>x.id);
     const initial=selectedRef.current.filter(id=>ids.includes(id)&&trustedRef.current.has(id));
     setSelectedAlgorithms(initial.length?initial:ids.filter(id=>trustedRef.current.has(id)).slice(0,1));setRows([]);setNotice("Authoritative parameter catalogue loaded from Python.");
    }else{
     const p=message.payload;if(p.validated!==true||typeof p.total_points!=="number"||typeof p.estimated_optimizer_runs!=="number"||typeof p.enabled_row_count!=="number"){setError("Python returned an invalid plan-validation response.");return;}
     setValidation({enabled_row_count:p.enabled_row_count,total_points:p.total_points,estimated_optimizer_runs:p.estimated_optimizer_runs});setNotice("Plan validated by Python. No optimization runs were started.");
    }
   }else if(message.type==="error"){pending.current=null;setBusy(null);if(operation==="sensitivity_catalogue")setCatalogueStatus("error");setValidation(null);setError(String(message.payload.message??"Sensitivity request failed."));setNotice(null);}
  }).then(fn=>{
    if(!active){fn();return;}stop=fn;
    if(!pending.current){
      const id=crypto.randomUUID();pending.current={id,operation:"sensitivity_catalogue"};setBusy("catalogue");setCatalogueStatus("loading");setError(null);
      void sendAdapterMessage("list_sensitivity_parameters",{},id).catch(reason=>{if(pending.current?.id!==id)return;pending.current=null;setBusy(null);setCatalogueStatus("error");setError(reason instanceof Error?reason.message:"Could not request the sensitivity catalogue.");});
    }
  }).catch(reason=>{if(active)setError(reason instanceof Error?reason.message:"Could not subscribe to sensitivity events.");});
  return()=>{active=false;stop?.();};
 },[connected,reloadToken]);
 const parameters=catalogue?.parameters??[],visible=parameters.filter(p=>p.algorithm===null||selectedAlgorithms.includes(p.algorithm)),blocked=busy!==null||optimizationBusy||!connected;
 const invalidate=()=>{setValidation(null);setError(null);setNotice(null);};
 const addRow=()=>{const used=new Set(rows.map(r=>r.parameter)),p=visible.find(x=>!used.has(x.key));if(!p||rows.length>=(catalogue?.limits.max_plan_rows??100))return;setRows(old=>[...old,makeRow(p)]);invalidate();};
 const updateRow=(id:string,patch:Partial<PlanRow>)=>{setRows(old=>old.map(r=>r.row_id===id?{...r,...patch}:r));invalidate();};
 const validate=async()=>{if(!catalogue||blocked||!selectedAlgorithms.length)return;invalidate();try{const payload=buildSensitivityValidationPayload({catalogue,selectedAlgorithms,rows,nRuns,seed});const id=crypto.randomUUID();pending.current={id,operation:"sensitivity_plan_validation"};setBusy("validate");await sendAdapterMessage("validate_sensitivity_plan",payload,id);}catch(reason){pending.current=null;setBusy(null);setError(reason instanceof Error?reason.message:"Plan validation failed.");}};
 return <section className="sensitivity-plan-panel">
  <header className="sensitivity-plan-header"><div><div className="eyebrow">M11.3 · SENSITIVITY ANALYSIS</div><h2>Sensitivity Plan</h2><p>Configure an algorithm-parameter sweep. Python owns the authoritative catalogue and validation.</p></div><span className={"sensitivity-engine-state "+(connected?"connected":"")}>{connected?"Engine connected":"Engine disconnected"}</span></header>
  {!connected&&<div className="sensitivity-empty">Connect the Python Engine to load sensitivity parameters.</div>}
  {connected&&catalogueStatus==="loading"&&<div className="sensitivity-empty">Loading the dynamic parameter catalogue from Python…</div>}
  {connected&&catalogueStatus==="error"&&<div className="sensitivity-error" role="alert">{error??"The sensitivity catalogue could not be loaded."}<button type="button" onClick={()=>{pending.current=null;setCatalogueStatus("idle");setError(null);setReloadToken(value=>value+1);}}>Retry</button></div>}
  {catalogue&&catalogueStatus==="ready"&&<>
   <section className="sensitivity-section"><div className="sensitivity-section-title"><div><h3>Algorithms</h3><p>Select the algorithms to include in the sweep.</p></div><span>{selectedAlgorithms.length} selected</span></div>
    <div className="sensitivity-algorithm-grid">{catalogue.algorithms.map(item=>{const ok=trusted.has(item.id);return <label className={"sensitivity-algorithm "+(!ok?"unavailable":"")} key={item.id}><input type="checkbox" checked={selectedAlgorithms.includes(item.id)} disabled={!ok||blocked} onChange={e=>{setSelectedAlgorithms(old=>e.target.checked?[...old,item.id]:old.filter(id=>id!==item.id));invalidate();}}/><span><b>{item.display_name}</b><small>{item.id} · API v{item.api_version}{ok?"":" · Not trusted/available"}</small></span></label>;})}</div>
    <small className="sensitivity-help">Custom algorithms are selectable only when Algorithm Manager confirms the currently registered SHA-256 revision is trusted.</small>
   </section>
   <section className="sensitivity-section"><div className="sensitivity-section-title"><div><h3>Plan</h3><p>Each parameter can appear only once. Enter comma-separated candidate values.</p></div><button type="button" onClick={addRow} disabled={blocked||!selectedAlgorithms.length||rows.length>=catalogue.limits.max_plan_rows||visible.every(p=>rows.some(r=>r.parameter===p.key))}>Add row</button></div>
    {!rows.length?<div className="sensitivity-empty">No plan rows yet. Add a parameter to begin.</div>:<div className="sensitivity-table-wrap"><table className="sensitivity-table"><thead><tr><th>Use</th><th>Parameter</th><th>Candidate values</th><th></th></tr></thead><tbody>
    {rows.map(row=>{const p=parameters.find(x=>x.key===row.parameter),options=visible.filter(x=>x.key===row.parameter||!rows.some(other=>other.parameter===x.key));return <tr key={row.row_id}>
     <td><input aria-label={"Enable "+(p?.label??row.parameter)} type="checkbox" checked={row.enabled} disabled={blocked} onChange={e=>updateRow(row.row_id,{enabled:e.target.checked})}/></td>
     <td><select aria-label="Sensitivity parameter" value={row.parameter} disabled={blocked} onChange={e=>{const next=parameters.find(x=>x.key===e.target.value);if(next)updateRow(row.row_id,{parameter:next.key,valuesText:formatSensitivityValues(next.default_values)});}}>{options.map(x=><option key={x.key} value={x.key}>{x.label}</option>)}</select>{p?.algorithm&&<small className="sensitivity-owner">{p.algorithm}</small>}{p?.unit&&<small className="sensitivity-owner">Unit: {p.unit}</small>}</td>
     <td><input aria-label={"Values for "+(p?.label??row.parameter)} value={row.valuesText} disabled={blocked||!row.enabled} onChange={e=>updateRow(row.row_id,{valuesText:e.target.value})} placeholder="e.g. 10, 20, 30"/><small>{p?.kind??"—"}{p?.min!==undefined?" · min "+p.min:""}{p?.max!==undefined?" · max "+p.max:""}{p?.choices?" · choices: "+p.choices.join(", "):""}</small></td>
     <td><button className="sensitivity-remove" type="button" aria-label="Remove plan row" disabled={blocked} onClick={()=>{setRows(old=>old.filter(x=>x.row_id!==row.row_id));invalidate();}}>Remove</button></td>
    </tr>;})}</tbody></table></div>}
   </section>
   <section className="sensitivity-section sensitivity-run-settings"><div><h3>Run settings</h3><p>Applied to each point unless the plan sweeps the global n_runs parameter.</p></div><label>Runs per point<input type="number" min={catalogue.limits.runs_per_point.min} max={catalogue.limits.runs_per_point.max} step="1" value={nRuns} disabled={blocked} onChange={e=>{setNRuns(e.target.value);invalidate();}}/></label><label>Experiment seed<input type="number" min={catalogue.limits.experiment_seed.min} max={catalogue.limits.experiment_seed.max} step="1" value={seed} disabled={blocked} onChange={e=>{setSeed(e.target.value);invalidate();}}/></label></section>
   <div className="sensitivity-actions"><button className="primary" type="button" onClick={()=>void validate()} disabled={blocked||!rows.length||!selectedAlgorithms.length}>{busy==="validate"?"Validating in Python…":"Validate plan"}</button><span>Preflight only · no optimization execution</span></div>
   {validation&&<section className="sensitivity-validation" role="status"><strong>Plan validated</strong><div><span>{validation.enabled_row_count} enabled rows</span><span>{validation.total_points} sweep points</span><span>{validation.estimated_optimizer_runs.toLocaleString()} estimated optimizer runs</span></div></section>}
  </>}
  {error&&catalogueStatus==="ready"&&<div className="sensitivity-error" role="alert">{error}</div>}{notice&&<div className="sensitivity-notice" role="status">{notice}</div>}
  {optimizationBusy&&<div className="sensitivity-warning">Plan editing and preflight are unavailable while an optimization is running.</div>}
 </section>;
}
