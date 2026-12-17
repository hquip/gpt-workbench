import { useCallback,useEffect,useRef,useState } from 'react'
import { Alert,App,Button,Card,Checkbox,Collapse,Drawer,Empty,Form,Input,InputNumber,Modal,Select,Space,Switch,Table,Tag,Tooltip,Typography } from 'antd'
import { CheckCircleOutlined,DownloadOutlined,FileTextOutlined,LinkOutlined,PauseCircleOutlined,PlayCircleOutlined,ReloadOutlined,SaveOutlined,SearchOutlined } from '@ant-design/icons'
import { apiFetch } from '@/lib/utils'
import { protocolApi,type ProtocolCatalog,type ProtocolJob,type ProtocolRow,type ProtocolProfile,type ProtocolEvent } from '@/api/protocolPayments'
import UPILinkMonitor from './UPILinkMonitor'

const {Text}=Typography
const states:Record<string,string>={queued:'等待启动',running:'运行中',stopping:'等待当前操作结束',finished:'已结束',failed:'失败',cancelled:'已取消',unknown:'需要对账',interrupted:'执行中断',paused:'Canary 已暂停',reconciled:'已记录人工对账',completed:'已完成',timed_out:'已超时'}
const stages:Record<string,string>={auth_gate:'AT 门禁',checkout:'Checkout',promotion:'Promotion',stripe_init:'Stripe 初始化',payment_method:'创建支付方式',confirm:'Confirm',approve:'Approve',poll:'Poll',redirect:'Provider Redirect',artifact:'产物',capability_probe:'资格探测',validation:'资格矩阵',routing:'准备出口',provider:'执行协议',completed:'完成',adapter:'执行器'}
const tierLabels={production:'已接入',canary:'试验功能',offline:'未启用'}
const active=(job:ProtocolJob)=>['queued','running','stopping'].includes(job.state)
const tone=(state?:string)=>state==='unknown'||state==='interrupted'?'warning':state==='completed'||state==='finished'?'success':state==='failed'?'error':state==='running'?'processing':'default'
const safeUrl=(url?:string)=>url?.startsWith('https://')||url?.startsWith('http://')?url:undefined
interface AccountRow {id:number;email:string;status:string;region?:string}
interface ProxyRow {id:number;url:string;region:string;is_active:boolean}
type FormValues=ProtocolProfile & {method:string;checkout_country:string;approve_country:string;billing_country:string;concurrency:number;canary:number;retries:number;timeout_seconds:number;recover_auth:boolean;matrix_json:string;blik_code:string}
const profileKeys=['checkout_proxy_ids','approve_proxy_ids','checkout_manual','approve_manual'] as const

export default function ProtocolPayments(){
  const {message}=App.useApp()
  const [form]=Form.useForm<FormValues>()
  const methodId=Form.useWatch('method',form) || 'paypal'
  const [catalog,setCatalog]=useState<ProtocolCatalog>()
  const [accounts,setAccounts]=useState<AccountRow[]>([])
  const [proxies,setProxies]=useState<ProxyRow[]>([])
  const [selected,setSelected]=useState<React.Key[]>([])
  const [query,setQuery]=useState('')
  const [jobs,setJobs]=useState<ProtocolJob[]>([])
  const [loading,setLoading]=useState(true)
  const [submitting,setSubmitting]=useState(false)
  const [saving,setSaving]=useState(false)
  const [loadError,setLoadError]=useState('')
  const [detail,setDetail]=useState<ProtocolJob>()
  const [events,setEvents]=useState<ProtocolEvent[]>([])
  const eventAfter=useRef(0)
  const [reconOpen,setReconOpen]=useState(false)
  const [reconForm]=Form.useForm()
  const method=catalog?.methods.find(m=>m.id===methodId)
  const refreshJobs=useCallback(async()=>setJobs(await protocolApi.jobs()),[])
  useEffect(()=>{
    let current=true
    Promise.all([protocolApi.methods(),protocolApi.profile(),apiFetch('/accounts?platform=chatgpt&page=1&page_size=1000'),apiFetch('/proxies'),protocolApi.jobs()]).then(([cat,profile,accountData,proxyData,jobData])=>{
      if(!current)return
      setCatalog(cat);setAccounts(accountData.items||[]);setProxies(Array.isArray(proxyData)?proxyData:proxyData.items||proxyData.proxies||[]);setJobs(jobData)
      form.setFieldsValue({...profile})
    }).catch(e=>current&&setLoadError(e.message||'协议支付数据加载失败')).finally(()=>current&&setLoading(false))
    return()=>{current=false}
  },[form])
  useEffect(()=>{const timer=window.setInterval(()=>refreshJobs().catch(()=>{}),4000);return()=>clearInterval(timer)},[refreshJobs])
  useEffect(()=>{
    if(!detail)return
    let current=true
    const id=detail.id
    let timer:number|undefined
    const refresh=async()=>{
      try{
        const [job,items]=await Promise.all([protocolApi.job(id),protocolApi.events(id,eventAfter.current)])
        if(!current)return
        setDetail(job)
        if(!active(job)&&timer!==undefined)window.clearInterval(timer)
        if(items.length){eventAfter.current=items[items.length-1].id;setEvents(prev=>[...prev,...items].slice(-500))}
      }catch(e){if(current)message.error(e instanceof Error?e.message:'报告加载失败')}
    }
    void refresh();timer=window.setInterval(refresh,2500)
    return()=>{current=false;clearInterval(timer)}
  },[detail?.id,message])
  const changeMethod=(id:string)=>{
    const next=catalog?.methods.find(m=>m.id===id)
    if(!next)return
    const approve=next.approve_countries?.[0]||catalog?.approve_countries[0]
    form.setFieldsValue({checkout_country:next.country,billing_country:next.country,approve_country:typeof approve==='string'?approve:approve?.code||'JP',blik_code:''})
  }
  const countryOptions=Array.from(new Map([...(catalog?.billing_countries||[]),...(catalog?.checkout_countries||[])].map(c=>[c.code,{value:c.code,label:c.label}])).values())
  const approveOptions=(method?.approve_countries||catalog?.approve_countries||[]).map(c=>typeof c==='string'?{value:c,label:c}:{value:c.code,label:c.label})
  const proxyOptions=proxies.filter(p=>p.is_active).map(p=>{
    let address='代理 '+p.id
    try{const u=new URL(p.url);address=u.hostname+(u.port?':'+u.port:'')}catch{/* legacy URL */}
    return {value:p.id,label:(p.region?p.region+' · ':'')+address}
  })
  const saveProfile=async()=>{setSaving(true);try{const values=form.getFieldsValue();await protocolApi.saveProfile(Object.fromEntries(profileKeys.map(k=>[k,values[k]??(k.endsWith('ids')?[]:'')])) as unknown as ProtocolProfile);message.success('出口配置已加密保存')}catch(e){message.error(e instanceof Error?e.message:'保存失败')}finally{setSaving(false)}}
  const submit=async(mode:'probe'|'extract')=>{
    if(!selected.length){message.info('请先选择账号');return}
    setSubmitting(true)
    try{
      await form.validateFields()
      const v=form.getFieldsValue(true) as FormValues;let matrix:unknown=[]
      try{matrix=v.matrix_json?.trim()?JSON.parse(v.matrix_json):[]}catch{throw Error('资格矩阵必须是 JSON 数组')}
      if(!Array.isArray(matrix))throw Error('资格矩阵必须是 JSON 数组')
      const {matrix_json:_,...options}=v
      const created=await protocolApi.create({...options,account_ids:selected.map(Number),mode,matrix})
      message.success('任务已创建');await refreshJobs();eventAfter.current=0;setEvents([]);setDetail(await protocolApi.job(created.job_id))
    }catch(e){if(e instanceof Error)message.error(e.message)}finally{setSubmitting(false)}
  }
  const openReport=async(job:ProtocolJob)=>{eventAfter.current=0;setEvents([]);setDetail(await protocolApi.job(job.id))}
  const action=async(job:ProtocolJob,kind:'stop'|'resume')=>{try{await protocolApi[kind](job.id);message.success(kind==='stop'?'已请求停止，等待当前操作结束':'已请求显式续跑');await refreshJobs()}catch(e){message.error(e instanceof Error?e.message:'操作失败')}}
  const exportReport=()=>{if(!detail)return;const blob=new Blob([JSON.stringify(detail,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=detail.id+'.json';a.click();URL.revokeObjectURL(url)}
  const rows=detail?.report.results||[]
  const counts=detail?.report.counts||{}
  const metrics=[['AT 200',counts.at_200??counts.authenticated??0],['符合资格',counts.eligible??0],['支付方式可见',counts.method_visible??0],['Approve 已确认',counts.approve_confirmed??0],['链接产物',counts.link_ready??0],['二维码产物',counts.qr_ready??0]]
  return <div className="protocol-panel">
    {loadError&&<Alert type="error" showIcon message={loadError}/>}
    <Alert type="info" showIcon message="资格探测会创建 Checkout 并读取支付方式，在 Confirm 前停止。提链结果表示链接或二维码已生成；最终支付状态以官方账单为准。"/>
    <div className="protocol-workbench">
      <Card title={<Space><span>选择 ChatGPT 账号</span><Tag>{selected.length} 已选</Tag></Space>} extra={<Input prefix={<SearchOutlined/>} value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索邮箱" className="protocol-search"/>}>
        <Table<AccountRow> size="small" rowKey="id" loading={loading} dataSource={accounts.filter(a=>a.email.toLowerCase().includes(query.toLowerCase()))} scroll={{x:420}} pagination={{pageSize:12,showSizeChanger:false}} rowSelection={{selectedRowKeys:selected,onChange:setSelected,preserveSelectedRowKeys:true}} columns={[{title:'邮箱',dataIndex:'email',ellipsis:true},{title:'国家',dataIndex:'region',width:65,render:v=>v||'—'},{title:'状态',dataIndex:'status',width:100,render:v=><Tag>{v}</Tag>}]} locale={{emptyText:<Empty description="请先在账号管理中导入 ChatGPT 账号"/>}}/>
        <div className="protocol-account-note">显示前 1000 个账号。令牌在执行前从账号库读取并即时检查。</div>
      </Card>
      <Card title="协议执行配置" extra={<Tag color={method?.release_tier==='offline'?'default':method?.release_tier==='canary'?'warning':'blue'}>{method?tierLabels[method.release_tier]:'加载中'}</Tag>}>
        <Form form={form} layout="vertical" initialValues={{method:'paypal',checkout_country:'US',approve_country:'JP',billing_country:'US',checkout_proxy_ids:[],approve_proxy_ids:[],checkout_manual:'',approve_manual:'',concurrency:1,canary:1,retries:0,timeout_seconds:30,recover_auth:true,matrix_json:'',blik_code:''}}>
          <Form.Item name="method" label="支付方式"><Select onChange={changeMethod} options={catalog?.methods.map(m=>({value:m.id,label:m.display_name+(m.release_tier==='canary'?' · 试验':'')}))}/></Form.Item>
          <p className="protocol-method-note">{method?.execution_note}</p>
          {methodId==='blik'&&<><Alert type="info" showIcon message="BLIK 确认会向银行提交支付动态码，仅支持单个账号；请按银行显示的金额确认。" style={{marginBottom:16}}/><Form.Item name="blik_code" label="BLIK 银行动态码"><Input.Password maxLength={6} inputMode="numeric" autoComplete="off" placeholder="本次银行提供的 6 位码"/></Form.Item></>}
          <div className="protocol-field-grid"><Form.Item name="checkout_country" label="Checkout 出口国家"><Select showSearch options={countryOptions}/></Form.Item><Form.Item name="approve_country" label="Approve 出口国家"><Select options={approveOptions}/></Form.Item><Form.Item name="billing_country" label="账单国家"><Select showSearch options={countryOptions}/></Form.Item></div>
          <div className="protocol-stage-list">{method?.stages.map(s=><span key={s}>{stages[s]||s}</span>)}</div>
          <Form.Item name="checkout_proxy_ids" label="Checkout 代理池"><Select mode="multiple" allowClear placeholder="选择已有代理" options={proxyOptions}/></Form.Item>
          <Form.Item name="checkout_manual" label="手动 Checkout 代理"><Input.TextArea rows={2} placeholder="每行一个代理 URL 或 IP:端口"/></Form.Item>
          <Form.Item name="approve_proxy_ids" label="Approve 代理池"><Select mode="multiple" allowClear placeholder="独立选择 Approve 代理" options={proxyOptions}/></Form.Item>
          <Form.Item name="approve_manual" label="手动 Approve 代理"><Input.TextArea rows={2} placeholder="每行一个代理 URL 或 IP:端口"/></Form.Item>
          <Button icon={<SaveOutlined/>} loading={saving} block onClick={saveProfile}>保存出口配置</Button>
          <Collapse ghost className="protocol-advanced" items={[{key:'advanced',label:'批量控制与资格矩阵',children:<><div className="protocol-field-grid"><Form.Item name="concurrency" label="方法并发"><InputNumber min={1} max={4} style={{width:'100%'}}/></Form.Item><Form.Item name="canary" label="试探批次数量" tooltip="先取前 N 个账号试探，0 为全量；试验方式要求大于 0"><InputNumber min={0} max={100} style={{width:'100%'}}/></Form.Item><Form.Item name="retries" label="安全重试次数"><InputNumber min={0} max={5} style={{width:'100%'}}/></Form.Item><Form.Item name="timeout_seconds" label="认证超时（秒）"><InputNumber min={10} max={300} style={{width:'100%'}}/></Form.Item></div><Form.Item name="recover_auth" label="401 分层恢复" valuePropName="checked" extra="RT → Cookie → 邮箱 OTP → Codex OAuth；新令牌经 HTTP 200 检查后保存。"><Switch/></Form.Item><Form.Item name="matrix_json" label="资格矩阵（JSON，可选）" extra='例如 [{"name":"US","registration_country":"US","sample_size":1}]'><Input.TextArea rows={4} spellCheck={false} placeholder="[]"/></Form.Item></>}]}/>
          <Space className="protocol-submit" wrap><Button icon={<SearchOutlined/>} loading={submitting} onClick={()=>submit('probe')} disabled={loading||!selected.length}>资格探测</Button><Button type="primary" icon={<LinkOutlined/>} loading={submitting} disabled={loading||!selected.length||!method?.available} onClick={()=>submit('extract')}>{methodId==='blik'?'提交 BLIK 确认':'开始提链'}</Button></Space>
        </Form>
      </Card>
    </div>
    <UPILinkMonitor />
    <Card title="协议支付任务" extra={<Button icon={<ReloadOutlined/>} onClick={()=>refreshJobs().catch(e=>message.error(e.message))}>刷新</Button>}>
      <Table<ProtocolJob> size="small" rowKey="id" dataSource={jobs} scroll={{x:820}} pagination={{pageSize:10,showSizeChanger:false}} columns={[
        {title:'任务',dataIndex:'id',render:(id:string)=><Text code>{id.slice(-10)}</Text>},
        {title:'方式',dataIndex:'method',render:(v:string)=>catalog?.methods.find(m=>m.id===v)?.display_name||v},
        {title:'模式',dataIndex:'mode',render:(v:string)=>v==='probe'?'资格探测':'协议提链'},
        {title:'账号',dataIndex:'total'},
        {title:'状态',dataIndex:'state',render:(v:string)=><Tag color={tone(v)}>{states[v]||v}</Tag>},
        {title:'产物 / 待对账',render:(_:unknown,j:ProtocolJob)=><span>{j.report.counts?.link_ready||0} 链接 · {j.report.counts?.qr_ready||0} QR · {j.report.counts?.reconciliation_required||0} 待核对</span>},
        {title:'操作',render:(_:unknown,j:ProtocolJob)=><Space><Button size="small" icon={<FileTextOutlined/>} onClick={()=>openReport(j).catch(e=>message.error(e.message))}>报告</Button>{active(j)?<Button size="small" icon={<PauseCircleOutlined/>} disabled={j.state==='stopping'} onClick={()=>action(j,'stop')}>停止</Button>:!['unknown','interrupted','reconciled'].includes(j.state)&&!(j.method==='blik'&&j.mode==='extract')&&<Tooltip title="仅续跑可安全重试的未完成项，已成功或未知结果不会重跑"><Button size="small" icon={<PlayCircleOutlined/>} onClick={()=>action(j,'resume')}>续跑</Button></Tooltip>}</Space>},
      ]}/>
    </Card>
    <Drawer width="min(1100px, 100vw)" open={!!detail} onClose={()=>setDetail(undefined)} title={<Space><FileTextOutlined/><span>协议支付报告</span><Tag color={tone(detail?.state)}>{states[detail?.state||'']||detail?.state}</Tag></Space>} extra={<Button icon={<DownloadOutlined/>} onClick={exportReport}>导出</Button>}>
      {detail?.error&&<Alert type="warning" showIcon message={detail.error} style={{marginBottom:16}}/>}
      {detail&&['unknown','interrupted'].includes(detail.state)&&<Alert type="warning" showIcon message="存在未知结果，已阻止自动续跑并保留账号占用。请核对官方账单后记录人工对账。" action={<Button onClick={()=>{reconForm.resetFields();setReconOpen(true)}}>记录对账</Button>} style={{marginBottom:16}}/>}
      {detail?.report.reconciliation&&<Alert type="info" showIcon message={'人工对账记录：'+(detail.report.reconciliation.resolution==='completed'?'官方已完成':'确认未执行')} description={detail.report.reconciliation.evidence} style={{marginBottom:16}}/>}
      <div className="protocol-report-metrics">{metrics.map(([label,value])=><div key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
      <p className="protocol-account-note">未明确返回的可见性与 Approve 结果记为未知；AT 200、资格通过和链接产物分别统计。</p>
      <Table<ProtocolRow> size="small" rowKey="account_ref" dataSource={rows} scroll={{x:1000}} pagination={{pageSize:10}} columns={[
        {title:'账号标识',dataIndex:'account_ref',render:(v:string)=><Text code>{v?.slice(0,10)||'—'}</Text>},
        {title:'AT 200',render:(_:unknown,r:ProtocolRow)=><Tag color={r.authenticated?'success':'default'}>{r.authenticated?'通过':'未通过'}</Tag>},
        {title:'资格',render:(_:unknown,r:ProtocolRow)=>r.eligible===true?'符合':r.eligible===false?'不符合':'未知'},
        {title:'支付方式可见',render:(_:unknown,r:ProtocolRow)=>r.method_visible===true?'可见':r.method_visible===false?'不可见':'未报告'},
        {title:'Approve',render:(_:unknown,r:ProtocolRow)=>r.approve_confirmed===true?'已确认':'未确认'},
        {title:'终态',dataIndex:'status',render:(v:string)=><Tag color={tone(v)}>{states[v]||v||'—'}</Tag>},
        {title:'阶段 / 原因',render:(_:unknown,r:ProtocolRow)=><Space direction="vertical" size={0}><Text>{stages[r.error_stage||'']||r.error_stage||'—'}</Text><Text type="secondary">{r.error||r.decision||'—'}</Text></Space>},
        {title:'重试',render:(_:unknown,r:ProtocolRow)=>r.requires_reconciliation?'须对账':r.retryable?'可安全重试':'不重试'},
        {title:'产物',render:(_:unknown,r:ProtocolRow)=><Space direction="vertical">{safeUrl(r.url||r.link)&&<a href={safeUrl(r.url||r.link)} target="_blank" rel="noreferrer">打开链接</a>}{r.qr_data&&<img src={r.qr_data} alt="支付二维码" width={100}/>}</Space>},
      ]}/>
      <h3 style={{marginTop:24}}>阶段事件</h3><Table<ProtocolEvent> size="small" rowKey="id" dataSource={[...events].reverse()} scroll={{x:650}} pagination={{pageSize:12}} columns={[{title:'时间',dataIndex:'at',render:(v:number)=>new Date(v*1000).toLocaleTimeString()},{title:'账号',dataIndex:'account_ref',render:(v:string)=>v?.slice(0,10)||'批次'},{title:'阶段',dataIndex:'stage',render:(v:string)=>stages[v]||v},{title:'状态',dataIndex:'status'},{title:'说明',dataIndex:'detail'}]}/>
      {detail?.method==='upi'&&<div style={{marginTop:24}}><UPILinkMonitor jobId={detail.id}/></div>}
    </Drawer>
    <Modal title="记录人工对账" open={reconOpen} okText="保存对账记录" onCancel={()=>setReconOpen(false)} onOk={async()=>{try{const v=await reconForm.validateFields();if(!detail)return;await protocolApi.reconcile(detail.id,v);setReconOpen(false);setDetail(await protocolApi.job(detail.id));await refreshJobs();message.success('已记录人工对账；不会自动重新执行')}catch(e){if(e instanceof Error)message.error(e.message)}}}>
      <Alert type="info" showIcon message="请先核对官方账单、支付渠道或订阅状态。此处记录你的核对结果，不代表服务器已向支付方验证。" style={{marginBottom:18}}/>
      <Form form={reconForm} layout="vertical"><Form.Item name="resolution" label="核对结果" rules={[{required:true}]}><Select options={[{value:'completed',label:'官方已完成'},{value:'not_executed',label:'确认未执行／未产生付款'}]}/></Form.Item><Form.Item name="evidence" label="核对依据" rules={[{required:true,min:8,message:'请填写核对依据，至少 8 个字符'}]}><Input.TextArea rows={3} placeholder="记录核对渠道、时间和订单参考号，不要填写卡号或密码"/></Form.Item><Form.Item name="confirmed" valuePropName="checked" rules={[{validator:(_,v)=>v?Promise.resolve():Promise.reject(Error('请确认已核对官方记录'))}]}><Checkbox><CheckCircleOutlined/>我已核对该批次全部未知项的官方记录</Checkbox></Form.Item></Form>
    </Modal>
  </div>
}
