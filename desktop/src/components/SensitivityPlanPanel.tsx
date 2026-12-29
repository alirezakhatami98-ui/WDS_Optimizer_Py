import { useEffect, useMemo, useRef, useState } from "react";
import { sendAdapterMessage, subscribeAdapter } from "../services/pythonBridge";
import { useAppState } from "../state/AppState";
import { buildSensitivityValidationPayload, formatSensitivityValues } from "./sensitivityPlan.mjs";
import "./SensitivityPlanPanel.css";

type Parameter = { key:string; label:string; kind:"int"|"float"|"bool"|"choice"|"str"; algorithm:string|null; default_values:Array<string|number|boolean>; min?:number; max?:number; step?:number; unit?:string; choices?:Array<string|number|boolean> };
type Catalogue = { contract_version:number; catalogue_revision:string; algorithms:Array<{id:string;display_name:string;api_version:number}>; parameters:Parameter[]; limits:{max_plan_rows:number;max_values_per_row:number;runs_per_point:{min:number;max:number};experiment_seed:{min:number;max:number}} };
type PlanRow = {row_id:string;parameter:string;algorithm:string;enabled:boolean;valuesText:string};
type Pending = {id:string;operation:"sensitivity_catalogue"|"sensitivity_plan_validation"};
type Validation = {enabled_row_count:number;total_points:number;estimated_optimizer_runs:number};
type PointResult = {row_id:string;point_index?:number;parameter:string;algorithm:string;value:string|number|boolean;status:string;best_score?:number|null;mean_score?:number|null;std_score?:number|null;feasible_pct?:number;elapsed_seconds?:number;error?:string;diagnostics?:Record<string,unknown>};
const isRecord=(v:unknown):v is Record<string,unknown>=>typeof v==="object"&&v!==null&&!Array.isArray(v);
function parseCatalogue(v:unknown):Catalogue|null {if(!isRecord(v)||v.contract_version!==1||typeof v.catalogue_revision!=="string"||!Array.isArray(v.algorithms)||!Array.isArray(v.parameters)||!isRecord(v.limits))return null;return v as unknown as Catalogue;}
function makeRow(p:Parameter,algorithm:string):PlanRow{return{row_id:crypto.randomUUID(),parameter:p.key,algorithm:p.algorithm??algorithm,enabled:true,valuesText:formatSensitivityValues(p.default_values)};}

export default function SensitivityPlanPanel(){
 const{state,dispatch}=useAppState(),connected=state.engine.status==="connected";
 const optimizationBusy=["accepted","running","cancelling"].includes(state.optimization.status);
 const sensitivityBusy=["accepted","running","cancelling"].includes(state.sensitivity.status);
 const[catalogue,setCatalogue]=useState<Catalogue|null>(null),[selectedAlgorithms,setSelectedAlgorithms]=useState<string[]>([]),[rows,setRows]=useState<PlanRow[]>([]);
 const[nRuns,setNRuns]=useState("1"),[seed,setSeed]=useState("1"),[catalogueStatus,setCatalogueStatus]=useState<"idle"|"loading"|"ready"|"error">("idle");
 const[busy,setBusy]=useState<"catalogue"|"validate"|"run"|null>(null),[validation,setValidation]=useState<Validation|null>(null);
 const[error,setError]=useState<string|null>(null),[notice,setNotice]=useState<string|null>(null),[reloadToken,setReloadToken]=useState(0);
 const[points,setPoints]=useState<PointResult[]>([]),[batchProgress,setBatchProgress]=useState<Record<string,unknown>|null>(null);
 const pending=useRef<Pending|null>(null),activeJobId=useRef<string|null>(null);
 const trusted=useMemo(()=>new Set(state.algorithmManagerCatalog.filter(item=>item.kind==="builtin"?item.status==="builtin"&&item.selectable:item.status==="trusted"&&item.trusted&&item.selectable&&!!item.sha256&&item.sha256===item.current_sha256).map(item=>item.id)),[state.algorithmManagerCatalog]);
 const trustedRef=useRef(trusted),selectedRef=useRef(state.config.selectedAlgorithms);trustedRef.current=trusted;selectedRef.current=state.config.selectedAlgorithms;

 useEffect(()=>{
  if(!connected){pending.current=null;activeJobId.current=null;setBusy(null);setCatalogue(null);setRows([]);setSelectedAlgorithms([]);setCatalogueStatus("idle");setValidation(null);return;}
  let active=true,unlisten:(()=>void)|null=null;
  void subscribeAdapter(message=>{
   if(!active)return;
   if(activeJobId.current&&message.request_id===activeJobId.current){
    const jobId=activeJobId.current;
    if(message.type==="accepted"&&message.payload.operation==="start_sensitivity_batch"){
     dispatch({type:"sensitivity/accepted",jobId,totalPoints:Number(message.payload.total_points??0)});
     setNotice("Sensitivity batch accepted by Python.");return;
    }
    if(message.type==="sensitivity_progress"){
     const progress=isRecord(message.payload.progress)?message.payload.progress:{};
     setBatchProgress(progress);
     dispatch({type:"sensitivity/progress",jobId,pointsDone:Number(message.payload.points_done??0),totalPoints:Number(message.payload.total_points??0),progress});return;
    }
    if(message.type==="sensitivity_point"){
     const point=message.payload as unknown as PointResult & {total_points?:number};
     setPoints(old=>[...old.filter(item=>item.point_index!==point.point_index),point].sort((a,b)=>(a.point_index??0)-(b.point_index??0)));
     dispatch({type:"sensitivity/progress",jobId,pointsDone:Number(point.point_index??0),totalPoints:Number(point.total_points??0),progress:batchProgress??{}});
     return;
    }
    if(message.type==="sensitivity_completed"){
     const p=message.payload,status=p.status==="completed"||p.status==="cancelled"||p.status==="failed"?p.status:"failed";
     const finalPoints=Array.isArray(p.points)?p.points as PointResult[]:[];
     setPoints(finalPoints);setBusy(null);setBatchProgress(null);activeJobId.current=null;
     dispatch({type:"sensitivity/completed",jobId,status,pointsDone:Number(p.points_done??0),totalPoints:Number(p.total_points??finalPoints.length),error:typeof p.error==="string"?p.error:undefined});
     if(status==="failed"){setError(String(p.error??"Sensitivity batch failed."));setNotice(null);}
     else{setError(null);setNotice(status==="cancelled"?"Batch cancelled. Completed and not-started points are retained.":"Sensitivity batch completed.");}
     return;
    }
    if(message.type==="error"){
     activeJobId.current=null;setBusy(null);const messageText=String(message.payload.message??"Sensitivity batch request failed.");
     setError(messageText);dispatch({type:"sensitivity/completed",jobId,status:"failed",pointsDone:0,totalPoints:0,error:messageText});return;
    }
   }
   if(!pending.current||message.request_id!==pending.current.id)return;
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
     setValidation({enabled_row_count:p.enabled_row_count,total_points:p.total_points,estimated_optimizer_runs:p.estimated_optimizer_runs});setNotice("Plan validated by Python. Ready to execute the batch.");
    }
   }else if(message.type==="error"){
    pending.current=null;setBusy(null);if(operation==="sensitivity_catalogue")setCatalogueStatus("error");setValidation(null);setError(String(message.payload.message??"Sensitivity request failed."));setNotice(null);
   }
  }).then(stop=>{
   if(!active){stop();return;}unlisten=stop;const id=crypto.randomUUID();pending.current={id,operation:"sensitivity_catalogue"};
   setBusy("catalogue");setCatalogueStatus("loading");setError(null);
   void sendAdapterMessage("list_sensitivity_parameters",{},id).catch(reason=>{if(pending.current?.id!==id)return;pending.current=null;setBusy(null);setCatalogueStatus("error");setError(reason instanceof Error?reason.message:"Could not request the sensitivity catalogue.");});
  }).catch(reason=>{if(active){setCatalogueStatus("error");setError(reason instanceof Error?reason.message:"Could not subscribe to sensitivity events.");}});
  return()=>{active=false;unlisten?.();};
 },[connected,reloadToken,dispatch]);

 const parameters=catalogue?.parameters??[],visible=parameters.filter(p=>p.algorithm===null||selectedAlgorithms.includes(p.algorithm));
 const blocked=busy!==null||optimizationBusy||sensitivityBusy||!connected;
 const invalidate=()=>{setValidation(null);setError(null);setNotice(null);};
 const addRow=()=>{const used=new Set(rows.map(r=>r.parameter)),p=visible.find(x=>!used.has(x.key));if(!p||rows.length>=(catalogue?.limits.max_plan_rows??100))return;setRows(old=>[...old,makeRow(p,selectedAlgorithms[0]??"")]);invalidate();};
 const updateRow=(id:string,patch:Partial<PlanRow>)=>{setRows(old=>old.map(r=>r.row_id===id?{...r,...patch}:r));invalidate();};
 const validationPayload=()=>{if(!catalogue)throw new Error("Sensitivity catalogue is not available.");return buildSensitivityValidationPayload({catalogue,selectedAlgorithms,rows,nRuns,seed});};
 const validate=async()=>{if(!catalogue||blocked||!selectedAlgorithms.length)return;invalidate();try{const payload=validationPayload(),id=crypto.randomUUID();pending.current={id,operation:"sensitivity_plan_validation"};setBusy("validate");await sendAdapterMessage("validate_sensitivity_plan",payload,id);}catch(reason){pending.current=null;setBusy(null);setError(reason instanceof Error?reason.message:"Plan validation failed.");}};
 const startBatch=async()=>{
  if(!catalogue||!validation||blocked||!selectedAlgorithms.length)return;invalidate();
  try{
   const c=state.config,num=(value:string,name:string)=>{const parsed=Number(value);if(!Number.isFinite(parsed))throw new Error(name+" must be finite.");return parsed;};
   const ns=num(c.population,"Population"),maxGen=num(c.generations,"Generations");
   if(!Number.isInteger(ns)||ns<4||!Number.isInteger(maxGen)||maxGen<5)throw new Error("Population must be an integer ≥ 4 and generations an integer ≥ 5.");
   if(!c.inpPath||!c.diameterPath||!c.costPath)throw new Error("Set the network, diameter-options, and cost file paths in Optimization Workspace first.");
   if(state.network.status!=="loaded"||!state.network.summary)throw new Error("Load the network before starting sensitivity analysis.");
   if(selectedAlgorithms.some(id=>!trusted.has(id)))throw new Error("Every selected algorithm must be trusted and available in Algorithm Manager.");
   const plan=validationPayload(),optimization={
    inp_path:c.inpPath,d_path:c.diameterPath,cost_path:c.costPath,diam_unit:c.diameterUnit,ns,max_gen:maxGen,
    constraints:{
     Pmin:{enabled:c.pminEnabled,value:num(c.pmin,"Pmin")},Pmax:{enabled:c.pmaxEnabled,value:num(c.pmax,"Pmax")},
     Vmin:{enabled:c.vminEnabled,value:num(c.vmin,"Vmin")},Vmax:{enabled:c.vmaxEnabled,value:num(c.vmax,"Vmax")}
    },
    fixed_pipe_ids:c.fixedPipeIds,constraint_policy:c.constraintPolicy,
    algorithm_params:Object.fromEntries(selectedAlgorithms.map(id=>[id,state.algorithmParams[id]??{}]))
   };
   const id=crypto.randomUUID();activeJobId.current=id;setPoints([]);setBatchProgress(null);setBusy("run");setNotice("Submitting the validated sensitivity batch to Python…");
   await sendAdapterMessage("start_sensitivity_batch",{...plan,optimization},id);
  }catch(reason){activeJobId.current=null;setBusy(null);setError(reason instanceof Error?reason.message:"Could not start sensitivity batch.");}
 };
 const cancelBatch=async()=>{
  const jobId=activeJobId.current;if(!jobId||!["accepted","running"].includes(state.sensitivity.status))return;
  dispatch({type:"sensitivity/cancelling",jobId});
  try{await sendAdapterMessage("cancel_sensitivity_batch",{target_job_id:jobId});setNotice("Cancellation requested. Python will stop at the next safe point boundary.");}
  catch(reason){setError(reason instanceof Error?reason.message:"Could not request cancellation.");}
 };

 return <section className="sensitivity-plan-panel">
  <header className="sensitivity-plan-header"><div><div className="eyebrow">M11.4 · SENSITIVITY ANALYSIS</div><h2>Sensitivity Plan & Batch</h2><p>Python owns validation, execution, and statistical aggregation.</p></div><span className={"sensitivity-engine-state "+(connected?"connected":"")}>{connected?"Engine connected":"Engine disconnected"}</span></header>
  {!connected&&<div className="sensitivity-empty">Connect the Python Engine to load sensitivity parameters.</div>}
  {connected&&catalogueStatus==="loading"&&<div className="sensitivity-empty">Loading the dynamic parameter catalogue from Python…</div>}
  {connected&&catalogueStatus==="error"&&<div className="sensitivity-error" role="alert">{error??"The sensitivity catalogue could not be loaded."}<button type="button" onClick={()=>{pending.current=null;setCatalogueStatus("idle");setError(null);setReloadToken(v=>v+1);}}>Retry</button></div>}
  {catalogue&&catalogueStatus==="ready"&&<>
   <section className="sensitivity-section"><div className="sensitivity-section-title"><div><h3>Algorithms</h3><p>Select algorithms to include in the sweep.</p></div><span>{selectedAlgorithms.length} selected</span></div>
    <div className="sensitivity-algorithm-grid">{catalogue.algorithms.map(item=>{const ok=trusted.has(item.id);return <label className={"sensitivity-algorithm "+(!ok?"unavailable":"")} key={item.id}><input type="checkbox" checked={selectedAlgorithms.includes(item.id)} disabled={!ok||blocked||rows.some(row=>row.algorithm===item.id)} onChange={e=>{setSelectedAlgorithms(old=>e.target.checked?[...old,item.id]:old.filter(id=>id!==item.id));invalidate();}}/><span><b>{item.display_name}</b><small>{item.id} · API v{item.api_version}{ok?"":" · Not trusted/available"}</small></span></label>;})}</div>
    <small className="sensitivity-help">Custom algorithms require the current trusted SHA-256 revision in Algorithm Manager.</small>
   </section>
   <section className="sensitivity-section"><div className="sensitivity-section-title"><div><h3>Plan</h3><p>Each parameter can appear only once. Enter comma-separated values.</p></div><button type="button" onClick={addRow} disabled={blocked||!selectedAlgorithms.length||rows.length>=catalogue.limits.max_plan_rows||visible.every(p=>rows.some(r=>r.parameter===p.key))}>Add row</button></div>
    {!rows.length?<div className="sensitivity-empty">No plan rows yet. Add a parameter to begin.</div>:<div className="sensitivity-table-wrap"><table className="sensitivity-table"><thead><tr><th>Use</th><th>Parameter</th><th>Algorithm</th><th>Candidate values</th><th></th></tr></thead><tbody>
    {rows.map(row=>{const p=parameters.find(x=>x.key===row.parameter),options=visible.filter(x=>x.key===row.parameter||!rows.some(other=>other.parameter===x.key));return <tr key={row.row_id}>
     <td><input aria-label={"Enable "+(p?.label??row.parameter)} type="checkbox" checked={row.enabled} disabled={blocked} onChange={e=>updateRow(row.row_id,{enabled:e.target.checked})}/></td>
     <td><select aria-label="Sensitivity parameter" value={row.parameter} disabled={blocked} onChange={e=>{const next=parameters.find(x=>x.key===e.target.value);if(next)updateRow(row.row_id,{parameter:next.key,algorithm:next.algorithm??(selectedAlgorithms.includes(row.algorithm)?row.algorithm:selectedAlgorithms[0]??""),valuesText:formatSensitivityValues(next.default_values)});}}>{options.map(x=><option key={x.key} value={x.key}>{x.label}</option>)}</select>{p?.algorithm&&<small className="sensitivity-owner">{p.algorithm}</small>}{p?.unit&&<small className="sensitivity-owner">Unit: {p.unit}</small>}</td>
     <td>{p?.algorithm?<span className="sensitivity-fixed-algorithm">{row.algorithm}</span>:<select aria-label="Algorithm for global parameter" value={row.algorithm} disabled={blocked} onChange={e=>updateRow(row.row_id,{algorithm:e.target.value})}>{selectedAlgorithms.map(id=><option key={id} value={id}>{id}</option>)}</select>}</td>
     <td><input aria-label={"Values for "+(p?.label??row.parameter)} value={row.valuesText} disabled={blocked||!row.enabled} onChange={e=>updateRow(row.row_id,{valuesText:e.target.value})} placeholder="e.g. 10, 20, 30"/><small>{p?.kind??"—"}{p?.min!==undefined?" · min "+p.min:""}{p?.max!==undefined?" · max "+p.max:""}{p?.choices?" · choices: "+p.choices.join(", "):""}</small></td>
     <td><button className="sensitivity-remove" type="button" aria-label="Remove plan row" disabled={blocked} onClick={()=>{setRows(old=>old.filter(x=>x.row_id!==row.row_id));invalidate();}}>Remove</button></td>
    </tr>;})}</tbody></table></div>}
   </section>
   <section className="sensitivity-section sensitivity-run-settings"><div><h3>Run settings</h3><p>Applied to each point unless the plan sweeps n_runs.</p></div><label>Runs per point<input type="number" min={catalogue.limits.runs_per_point.min} max={catalogue.limits.runs_per_point.max} step="1" value={nRuns} disabled={blocked} onChange={e=>{setNRuns(e.target.value);invalidate();}}/></label><label>Experiment seed<input type="number" min={catalogue.limits.experiment_seed.min} max={catalogue.limits.experiment_seed.max} step="1" value={seed} disabled={blocked} onChange={e=>{setSeed(e.target.value);invalidate();}}/></label></section>
   <div className="sensitivity-actions"><button type="button" onClick={()=>void validate()} disabled={blocked||!rows.length||!selectedAlgorithms.length}>{busy==="validate"?"Validating…":"Validate plan"}</button><button className="primary" type="button" onClick={()=>void startBatch()} disabled={blocked||!validation||!rows.length||!selectedAlgorithms.length}>Run batch</button><button type="button" onClick={()=>void cancelBatch()} disabled={!activeJobId.current||!["accepted","running"].includes(state.sensitivity.status)}>Cancel batch</button></div>
   {validation&&<section className="sensitivity-validation" role="status"><strong>Plan validated</strong><div><span>{validation.enabled_row_count} enabled rows</span><span>{validation.total_points} sweep points</span><span>{validation.estimated_optimizer_runs.toLocaleString()} estimated optimizer runs</span></div></section>}
  </>}
  {sensitivityBusy&&<section className="sensitivity-section sensitivity-job-status" role="status"><div className="sensitivity-section-title"><div><h3>Batch execution · {state.sensitivity.status}</h3><p>{state.sensitivity.pointsDone} / {state.sensitivity.totalPoints} points finalized</p></div><span>{state.sensitivity.totalPoints?Math.round(100*state.sensitivity.pointsDone/state.sensitivity.totalPoints):0}%</span></div>{batchProgress&&<small>{String(batchProgress.Algorithm??"Algorithm")} · run {String(batchProgress.RunIndex??"—")} / {String(batchProgress.NumberOfRuns??"—")} · generation {String(batchProgress.Generation??"—")} / {String(batchProgress.MaxGenerations??"—")}</small>}<div className="sensitivity-progress-track"><div style={{width:String(state.sensitivity.totalPoints?100*state.sensitivity.pointsDone/state.sensitivity.totalPoints:0)+"%"}}/></div></section>}
  {points.length>0&&<section className="sensitivity-section"><div className="sensitivity-section-title"><div><h3>Point results</h3><p>Execution status is distinct from hydraulic feasibility. GA diagnostics show the effective configuration and observed operator activity.</p></div><span>{points.length} / {validation?.total_points??points.length} listed</span></div><div className="sensitivity-table-wrap"><table className="sensitivity-results-table"><thead><tr><th>Parameter</th><th>Algorithm</th><th>Value</th><th>Status</th><th>Best</th><th>Mean</th><th>Std</th><th>Feasible</th><th>Time</th><th>Execution diagnostics</th></tr></thead><tbody>{points.map((point,index)=><tr key={point.row_id+"-"+String(point.point_index??index)+"-"+String(point.value)}><td>{point.parameter}</td><td>{point.algorithm}</td><td>{String(point.value)}</td><td><span className={"sensitivity-point-status status-"+point.status.toLowerCase()}>{point.status}</span>{point.error&&<small>{point.error}</small>}</td><td>{Number.isFinite(point.best_score)?Number(point.best_score).toLocaleString(undefined,{maximumFractionDigits:2}):"—"}</td><td>{Number.isFinite(point.mean_score)?Number(point.mean_score).toLocaleString(undefined,{maximumFractionDigits:2}):"—"}</td><td>{Number.isFinite(point.std_score)?Number(point.std_score).toLocaleString(undefined,{maximumFractionDigits:2}):"—"}</td><td>{Number.isFinite(point.feasible_pct)?Number(point.feasible_pct).toFixed(1)+"%":"—"}</td><td>{Number.isFinite(point.elapsed_seconds)?Number(point.elapsed_seconds).toFixed(1)+" s":"—"}</td><td>{point.diagnostics&&Object.keys(point.diagnostics).length>0?<details className="sensitivity-execution-diagnostics"><summary>Inspect</summary><pre>{JSON.stringify(point.diagnostics,null,2)}</pre></details>:"—"}</td></tr>)}</tbody></table></div></section>}
  {error&&<div className="sensitivity-error" role="alert">{error}</div>}{notice&&<div className="sensitivity-notice" role="status">{notice}</div>}
  {optimizationBusy&&<div className="sensitivity-warning">Sensitivity editing and execution are unavailable while an optimization is running.</div>}
 </section>;
}
