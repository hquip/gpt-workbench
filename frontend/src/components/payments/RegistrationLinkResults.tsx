import { useEffect, useState } from 'react'
import { Alert, Space, Table, Tag, Typography } from 'antd'
import { Link } from 'react-router-dom'
import { protocolApi, type ProtocolJob, type ProtocolRow } from '@/api/protocolPayments'
import UPILinkMonitor from './UPILinkMonitor'

export interface RegistrationAutoLinkState {
  enabled?: boolean; state: string; job_id?: string; ready?: number; total?: number; error?: string
}
const states: Record<string,string>={waiting_registration:'等待注册完成',queued:'等待提链',running:'正在提链',stopping:'正在停止',finished:'提链结束',failed:'提链未完成',unknown:'结果待核对',interrupted:'执行中断',cancelled:'已停止提链',skipped:'没有可提链的账号',paused:'已暂停'}
const rowStates: Record<string,string>={completed:'已生成',failed:'未完成',unknown:'待核对',cancelled:'已取消',pending:'处理中'}
const usableUrl=(row:ProtocolRow)=>[row.url,row.link,row.instructions_url].find(value=>value?.startsWith('https://'))

export default function RegistrationLinkResults({value}:{value:RegistrationAutoLinkState}) {
  const [job,setJob]=useState<ProtocolJob>()
  const [error,setError]=useState('')
  useEffect(()=>{
    let cancelled=false,timer:number|undefined
    setJob(undefined);setError('')
    if(!value.job_id)return
    const id=value.job_id
    const load=async()=>{
      try {
        const next=await protocolApi.job(id)
        if(cancelled)return
        setJob(next);setError('')
        if(['queued','running','stopping'].includes(next.state))timer=window.setTimeout(load,2000)
      }catch(e){if(!cancelled){setError(e instanceof Error?e.message:'提链状态读取失败');timer=window.setTimeout(load,5000)}}
    }
    void load()
    return()=>{cancelled=true;window.clearTimeout(timer)}
  },[value.job_id])
  const rows=job?.report.results || []
  const state=job?.state || value.state
  return <div style={{marginTop:16,marginBottom:12}}>
    <Space wrap style={{marginBottom:8}}>
      <Typography.Text strong>自动 UPI 提链</Typography.Text>
      <Tag color={state==='unknown'?'warning':['queued','running'].includes(state)?'processing':'default'}>{states[state]||state}</Tag>
      {value.ready!=null&&<Typography.Text>已生成 {value.ready}/{value.total}</Typography.Text>}
      <Link to="/payments">查看协议支付任务</Link>
    </Space>
    {(error||value.error)&&<Alert type="warning" showIcon message={error||value.error} style={{marginBottom:8}} />}
    {state==='unknown'&&<Alert type="warning" showIcon message="结果尚未确认，请先核对官方账单；本任务不会自动重新提链。" style={{marginBottom:8}} />}
    {rows.length>0&&<Table<ProtocolRow> size="small" pagination={false} rowKey="account_ref" dataSource={rows} scroll={{x:520}} columns={[
      {title:'账号',dataIndex:'account_ref',ellipsis:true},
      {title:'识别模式',render:(_,row)=><Space><Tag>{row.checkout_mode?.toUpperCase()||'未确认'}</Tag>{row.execution_mode==='cpmt'&&<Tag>CPMT</Tag>}</Space>},
      {title:'结果',render:(_,row)=>rowStates[row.status||'']||row.status||'待确认'},
      {title:'链接',render:(_,row)=>{const url=usableUrl(row);return url?<Typography.Link href={url} target="_blank" rel="noopener noreferrer">打开链接</Typography.Link>:<Typography.Text type="secondary">{row.error||'暂无链接'}</Typography.Text>}},
    ]}/>}
    {value.job_id&&<UPILinkMonitor jobId={value.job_id} />}
  </div>
}
