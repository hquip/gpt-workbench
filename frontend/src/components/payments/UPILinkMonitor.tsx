import { useCallback,useEffect,useRef,useState } from 'react'
import { App,Button,Card,Empty,Space,Table,Tag,Tooltip,Typography } from 'antd'
import { ReloadOutlined,SafetyCertificateOutlined } from '@ant-design/icons'
import { protocolApi,type UPILinkWatch } from '@/api/protocolPayments'
import { upiCountdown,upiErrorLabels,upiLinkLabels,upiSubscriptionLabels } from '@/lib/upiMonitor'

const timeLabel=(value?:number)=>value?new Date(value*1000).toLocaleString('zh-CN'):'尚未检查'
const errorLabel=(value?:string)=>value?(upiErrorLabels[value]||(/^http_\d+$/.test(value)?'官方页面返回 '+value.slice(5):'本次状态未能确认')):''
const amountLabel=(item:UPILinkWatch)=>{
  if(item.amount_minor==null)return '未报告'
  const currency=item.currency||'INR'
  try{return new Intl.NumberFormat('zh-CN',{style:'currency',currency}).format(item.amount_minor/100)}catch{return currency+' '+(item.amount_minor/100).toFixed(2)}
}

export default function UPILinkMonitor({jobId}:{jobId?:string}){
  const {message}=App.useApp()
  const [items,setItems]=useState<UPILinkWatch[]>([])
  const [loading,setLoading]=useState(true)
  const [error,setError]=useState('')
  const [now,setNow]=useState(Date.now()/1000)
  const offset=useRef(0)
  const epoch=useRef(0)
  const sequence=useRef(0)
  const [busy,setBusy]=useState<Record<string,boolean>>({})
  const load=useCallback(async()=>{
    const request=++sequence.current,currentEpoch=epoch.current
    try{
      const data=await protocolApi.links(jobId)
      if(currentEpoch!==epoch.current||request!==sequence.current)return
      offset.current=data.server_time-Date.now()/1000
      setNow(data.server_time);setItems(data.items);setError('')
    }catch(e){if(currentEpoch===epoch.current)setError(e instanceof Error?e.message:'状态加载失败')}
    finally{if(currentEpoch===epoch.current)setLoading(false)}
  },[jobId])
  useEffect(()=>{
    epoch.current++;setItems([]);setLoading(true);void load()
    const timer=window.setInterval(load,10000)
    return()=>{epoch.current++;window.clearInterval(timer)}
  },[load])
  useEffect(()=>{
    if(!items.some(item=>!['authorized','failed','cancelled','expired'].includes(item.state)&&item.expires_at))return
    const timer=window.setInterval(()=>setNow(Date.now()/1000+offset.current),1000)
    return()=>window.clearInterval(timer)
  },[items])
  const act=async(item:UPILinkWatch,kind:'refresh'|'subscription')=>{
    const key=item.job_id+item.account_ref+kind
    setBusy(prev=>({...prev,[key]:true}))
    try{
      if(kind==='refresh'){
        await protocolApi.refreshLink(item.job_id,item.account_ref)
        message.success('已安排后台检查')
      }else{
        await protocolApi.subscription(item.job_id,item.account_ref)
      }
      await load()
    }catch(e){message.error(e instanceof Error?e.message:'检查失败')}
    finally{setBusy(prev=>({...prev,[key]:false}))}
  }
  return <Card className="upi-link-monitor" title="UPI 链接监测" extra={<Button size="small" icon={<ReloadOutlined/>} onClick={load}>刷新列表</Button>}>
    <p className="protocol-account-note">{jobId?'显示本任务的链接。':'显示最近 100 条链接。'}服务器后台持续检查，关闭网页后仍会跟踪。倒计时以官方指引页为准；客户完成授权后，订阅状态需另行核实。</p>
    {error&&<Typography.Paragraph type="warning">{error}</Typography.Paragraph>}
    <Table<UPILinkWatch> rowKey={r=>r.job_id+':'+r.account_ref} size="small" loading={loading} dataSource={items} scroll={{x:1000}} pagination={{pageSize:8,showSizeChanger:false}} locale={{emptyText:<Empty description="UPI 指引链接生成后自动开始监测"/>}} columns={[
      {title:'任务 / 账号',key:'account',width:145,render:(_,r)=><Space direction="vertical" size={1}><Typography.Text code>{r.job_id.slice(-10)}</Typography.Text><Typography.Text type="secondary">{r.account_ref.slice(0,10)}</Typography.Text></Space>},
      {title:'链接状态',key:'state',width:155,render:(_,r)=><Space direction="vertical" size={3}><Tag color={r.state==='authorized'?'success':r.state==='waiting'?'processing':r.state==='failed'?'error':'default'}>{upiLinkLabels[r.state]||r.state}</Tag>{r.error&&<Tooltip title={errorLabel(r.error)}><Typography.Text type="warning" style={{fontSize:10}}>本次检查未确认</Typography.Text></Tooltip>}{r.tracking==='paused'&&<Typography.Text type="secondary">自动检查已暂停</Typography.Text>}</Space>},
      {title:'指引页有效期',key:'expiry',width:165,render:(_,r)=><Space direction="vertical" size={1}><span className="upi-countdown">{upiCountdown(r,now)}</span>{r.expires_at&&!['authorized','failed','cancelled'].includes(r.state)&&<Typography.Text type="secondary" style={{fontSize:10}}>{timeLabel(r.expires_at)}</Typography.Text>}</Space>},
      {title:'页面金额 / 类型',key:'amount',width:150,render:(_,r)=><Space direction="vertical" size={1}><span>{amountLabel(r)}</span><Typography.Text type="secondary">{r.kind==='mandate'?'自动扣款授权':r.kind==='payment'?'付款链接':'类型待确认'}</Typography.Text></Space>},
      {title:'Plus / 订阅',key:'subscription',width:160,render:(_,r)=><Space direction="vertical" size={2}><Tag color={r.subscription?.state==='plus_active'?'success':'default'}>{upiSubscriptionLabels[r.subscription?.state||'unknown']}</Tag>{r.subscription?.reason&&<Typography.Text type="secondary" style={{fontSize:10}}>{errorLabel(r.subscription.reason)}</Typography.Text>}</Space>},
      {title:'最近读取',key:'checked',width:160,render:(_,r)=><Space direction="vertical" size={1}><span>{timeLabel(r.checked_at)}</span>{r.checking&&<Typography.Text type="secondary">检查中…</Typography.Text>}</Space>},
      {title:'操作',key:'actions',width:170,render:(_,r)=><Space wrap><Button size="small" icon={<ReloadOutlined/>} loading={busy[r.job_id+r.account_ref+'refresh']} disabled={r.checking} onClick={()=>act(r,'refresh')}>查链接</Button><Button size="small" icon={<SafetyCertificateOutlined/>} loading={busy[r.job_id+r.account_ref+'subscription']} onClick={()=>act(r,'subscription')}>查订阅</Button></Space>},
    ]}/>
  </Card>
}
