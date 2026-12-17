import { apiFetch } from '@/lib/utils'

export interface ProtocolMethod {id:string;display_name:string;country:string;currency:string;stripe_type:string;release_tier:'production'|'canary'|'offline';available:boolean;execution_note:string;stages:string[];approve_countries?:({code:string;label:string}|string)[]}
export interface ProtocolCatalog {methods:ProtocolMethod[];revision:string;billing_countries:{code:string;label:string}[];checkout_countries:{code:string;label:string}[];approve_countries:{code:string;label:string}[]}
export interface ProtocolProfile {checkout_proxy_ids:number[];approve_proxy_ids:number[];checkout_manual:string;approve_manual:string}
export interface ProtocolRow {account_ref:string;checkout_mode?:string;execution_mode?:string;instructions_url?:string;status?:string;ok?:boolean;error?:string;error_code?:string;error_stage?:string;decision?:string;eligible?:boolean;authenticated?:boolean;retryable?:boolean;requires_reconciliation?:boolean;side_effect_started?:boolean;url?:string;link?:string;qr_data?:string;attempts?:number;payment_method_types?:string[];method_visible?:boolean;approve_confirmed?:boolean;auth?:{probe?:{status_code?:number}}}
export interface ProtocolReport {counts?:Record<string,number>;results?:ProtocolRow[];canary_state?:{paused?:boolean;reason?:string};matrix?:Record<string,unknown>[];reconciliation?:{resolution:string;evidence:string;source:string}}
export interface ProtocolJob {id:string;method:string;mode:string;state:string;total:number;created_at:number;updated_at:number;error:string;stop_requested:boolean;report:ProtocolReport;artifacts?:Record<string,ProtocolRow>}
export interface ProtocolEvent {id:number;at:number;stage?:string;status?:string;account_ref?:string;detail?:string;attempt?:number}
export interface UPISubscription {state:'unknown'|'plus_active'|'subscription_active'|'free';checked_at?:number;reason?:string;plan?:string;http_status?:number}
export interface UPILinkWatch {job_id:string;account_ref:string;state:'pending'|'unknown'|'waiting'|'authorized'|'failed'|'cancelled'|'expired';intent_state?:string;kind?:'mandate'|'payment'|'unknown';expires_at?:number|null;amount_minor?:number|null;currency?:string;created_at:number;checked_at:number;observed_at:number;next_check:number;checking:boolean;tracking?:string;error?:string;subscription?:UPISubscription}
const root='/payments/protocol'
export const protocolApi={
  methods:():Promise<ProtocolCatalog> => apiFetch(root+'/methods'),
  profile:():Promise<Partial<ProtocolProfile>> => apiFetch(root+'/profile'),
  saveProfile:(body:ProtocolProfile)=>apiFetch(root+'/profile',{method:'PUT',body:JSON.stringify(body)}),
  jobs:async():Promise<ProtocolJob[]> => (await apiFetch(root+'/jobs')).items || [],
  create:(body:Record<string,unknown>):Promise<{job_id:string}>=>apiFetch(root+'/jobs',{method:'POST',body:JSON.stringify(body)}),
  job:(id:string):Promise<ProtocolJob>=>apiFetch(root+'/jobs/'+encodeURIComponent(id)),
  events:async(id:string,after=0):Promise<ProtocolEvent[]> => (await apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/events?after='+after)).items || [],
  stop:(id:string)=>apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/stop',{method:'POST'}),
  resume:(id:string)=>apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/resume',{method:'POST'}),
  reconcile:(id:string,body:Record<string,unknown>)=>apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/reconciliation',{method:'POST',body:JSON.stringify(body)}),
  links:(jobId?:string):Promise<{items:UPILinkWatch[];server_time:number}>=>apiFetch(root+'/links'+(jobId?'?job_id='+encodeURIComponent(jobId):'')),
  refreshLink:(id:string,ref:string)=>apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/links/'+encodeURIComponent(ref)+'/refresh',{method:'POST'}),
  subscription:(id:string,ref:string):Promise<UPISubscription>=>apiFetch(root+'/jobs/'+encodeURIComponent(id)+'/links/'+encodeURIComponent(ref)+'/subscription',{method:'POST'}),
}
