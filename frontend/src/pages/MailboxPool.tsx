import { useCallback,useEffect,useState } from 'react'
import { Link,useNavigate } from 'react-router-dom'
import { Alert,App,Button,Card,Form,Input,Modal,Popconfirm,Select,Space,Switch,Table,Tag,Typography } from 'antd'
import { PlusOutlined,ReloadOutlined,UploadOutlined } from '@ant-design/icons'
import { PageHeader } from '@/components/Workspace'
import { apiFetch } from '@/lib/utils'

type Row={id:number;email:string;account_type:string;status:string;enabled:boolean;has_credentials:boolean;created_at:string;last_used?:string}
const states:Record<string,{label:string;color:string}>={available:{label:'可用',color:'green'},in_use:{label:'使用中',color:'processing'},used:{label:'已使用',color:'blue'},failed:{label:'异常',color:'red'},disabled:{label:'已停用',color:'default'}}
const date=(value?:string)=>value?new Date(value).toLocaleString():'—'

export default function MailboxPool(){
  const {message}=App.useApp();const navigate=useNavigate();const [form]=Form.useForm()
  const [data,setData]=useState<any>({items:[],stats:{},available_by_kind:{}})
  const [loading,setLoading]=useState(false);const [saving,setSaving]=useState(false)
  const [kind,setKind]=useState('');const [query,setQuery]=useState('');const [page,setPage]=useState(1)
  const [mode,setMode]=useState<'single'|'batch'|null>(null);const [format,setFormat]=useState('mailapi_url')
  const [errors,setErrors]=useState<string[]>([]);const [content,setContent]=useState('')
  const [cfg,setCfg]=useState<any>({});const [source,setSource]=useState('mailapi')
  const load=useCallback(async()=>{
    setLoading(true)
    try{setData(await apiFetch('/mail-imports/pool?'+new URLSearchParams({page:String(page),kind,email:query})))}
    catch(e){message.error(e instanceof Error?e.message:'邮箱池读取失败')}
    finally{setLoading(false)}
  },[page,kind,query,message])
  useEffect(()=>{void load()},[load])
  useEffect(()=>{apiFetch('/config').then(value=>{
    setCfg({mail_provider:value.mail_provider,mail_import_source:value.mail_import_source,private_mailbox_domain:value.private_mailbox_domain,private_mailbox_api_url:value.private_mailbox_api_url})
    if(['outlook','hotmail','mailapi'].includes(value.mail_import_source))setSource(value.mail_import_source==='mailapi'?'mailapi':'outlook')
  }).catch(()=>{})},[])
  const open=(next:'single'|'batch')=>{setErrors([]);form.resetFields();setContent('');setMode(next)}
  const add=async()=>{
    let payload=content.trim()
    if(mode==='single'){
      const value=await form.validateFields()
      const fields=format==='mailapi_url'?[value.email,value.mailapi_url]:[value.email,value.password,value.client_id,value.refresh_token]
      if(fields.some(v=>String(v||'').includes('----')||/[\r\n]/.test(String(v||'')))){message.error('单个字段不能包含换行或 ----');return}
      payload=fields.join('----')
    }
    if(!payload){message.info('请填写邮箱资料');return}
    setSaving(true);setErrors([])
    try{
      const result=await apiFetch('/mail-imports',{method:'POST',body:JSON.stringify({type:'microsoft',content:payload,enabled:true,bind_to_config:false})})
      if(result.summary.success){message.success('已添加 '+result.summary.success+' 个邮箱');if(mode==='single')setSource(format==='mailapi_url'?'mailapi':'outlook');setPage(1);await load()}
      if(result.summary.failed)setErrors(result.errors||['部分邮箱未能导入'])
      else {setMode(null);setContent('');form.resetFields()}
    }catch(e){setErrors([e instanceof Error?e.message:'导入失败'])}
    finally{setSaving(false)}
  }
  const update=async(row:Row,enabled:boolean)=>{
    try{await apiFetch('/mail-imports/pool/'+row.id,{method:'PATCH',body:JSON.stringify({enabled})});await load()}
    catch(e){message.error(e instanceof Error?e.message:'操作失败')}
  }
  const remove=async(row:Row)=>{
    try{await apiFetch('/mail-imports/pool/'+row.id,{method:'DELETE'});await load()}
    catch(e){message.error(e instanceof Error?e.message:'删除失败')}
  }
  const saveDefault=async()=>{
    try{await apiFetch('/config',{method:'PUT',body:JSON.stringify({data:{mail_provider:'microsoft',mail_import_source:source}})});setCfg({...cfg,mail_provider:'microsoft',mail_import_source:source});message.success('默认注册邮箱已切换到邮箱池')}
    catch(e){message.error(e instanceof Error?e.message:'保存失败')}
  }
  const sourceLabel=cfg.mail_provider==='private_mailbox'?'私有域名邮箱：'+(cfg.private_mailbox_domain||'未配置'):['microsoft','outlook','mail_import'].includes(cfg.mail_provider)?'注册邮箱池':cfg.mail_provider||'未配置'
  return <div className="mailbox-pool-page">
    <PageHeader eyebrow="REGISTRATION MAILBOXES" title="注册邮箱池" description="添加你已有的邮箱，GPT 注册任务自动领取地址并读取验证码。" actions={<Space wrap><Button icon={<ReloadOutlined/>} onClick={()=>void load()}>刷新</Button><Button icon={<UploadOutlined/>} onClick={()=>open('batch')}>批量导入</Button><Button type="primary" icon={<PlusOutlined/>} onClick={()=>open('single')}>添加邮箱</Button></Space>}/>
    <div className="mailbox-pool-stats">{[['total','全部邮箱'],['available','可用'],['in_use','使用中'],['used','已使用'],['failed','异常']].map(([key,label])=><Card key={key} size="small"><Typography.Text type="secondary">{label}</Typography.Text><div className="mailbox-pool-number">{data.stats?.[key]||0}</div></Card>)}</div>
    <Card title="从邮箱池注册 GPT" style={{marginTop:20}}>
      <Space direction="vertical" size={14} style={{width:'100%'}}>
        <Typography.Text type="secondary">当前默认：{sourceLabel}。任务只领取启用且未使用的邮箱，已注册的地址会自动跳过。</Typography.Text>
        <Space wrap><Select aria-label="注册邮箱类型" value={source} onChange={setSource} style={{width:255}} options={[{value:'outlook',label:'Outlook / Hotmail（OAuth）'},{value:'mailapi',label:'任意邮箱＋收件 URL'}]}/><Button onClick={saveDefault}>设为默认注册来源</Button><Button type="primary" onClick={()=>navigate('/register?mail_source='+source)}>去注册 GPT</Button></Space>
        <Typography.Text type="secondary">邮箱需要可用的收信凭据。只填写邮箱地址，程序无法读取验证码。</Typography.Text>
      </Space>
    </Card>
    <Card title="已添加的邮箱" style={{marginTop:20}} extra={<Space wrap><Input.Search placeholder="搜索邮箱" allowClear onSearch={value=>{setPage(1);setQuery(value)}} style={{width:210}}/><Select aria-label="筛选邮箱类型" value={kind} onChange={value=>{setKind(value);setPage(1)}} style={{width:160}} options={[{value:'',label:'全部类型'},{value:'microsoft_oauth',label:'微软 OAuth'},{value:'mailapi_url',label:'收件 URL'}]}/></Space>}>
      <Table<Row> rowKey="id" loading={loading} dataSource={data.items} scroll={{x:900}} pagination={{current:page,total:data.total,pageSize:20,showSizeChanger:false,onChange:setPage}} locale={{emptyText:'还没有添加邮箱，点击右上角“添加邮箱”或“批量导入”'}} columns={[
        {title:'邮箱',dataIndex:'email',width:270,render:value=><Typography.Text copyable ellipsis={{tooltip:value}} style={{maxWidth:245}}>{value}</Typography.Text>},
        {title:'收码方式',dataIndex:'account_type',width:130,render:value=><Tag color={value==='mailapi_url'?'purple':'blue'}>{value==='mailapi_url'?'收件 URL':'微软 OAuth'}</Tag>},
        {title:'状态',dataIndex:'status',width:95,render:value=><Tag color={states[value]?.color}>{states[value]?.label||'未知'}</Tag>},
        {title:'收信凭据',dataIndex:'has_credentials',width:100,render:value=><Typography.Text type={value?'secondary':'danger'}>{value?'已保存':'缺少'}</Typography.Text>},
        {title:'最近领取',dataIndex:'last_used',width:180,render:date},
        {title:'启用',dataIndex:'enabled',width:80,render:(value,row)=><Switch size="small" checked={value} disabled={row.status==='in_use'} onChange={next=>void update(row,next)}/>},
        {title:'操作',width:75,render:(_,row)=><Popconfirm title="删除该邮箱记录？" description="此操作不会删除已有 GPT 账号。" onConfirm={()=>remove(row)}><Button type="link" danger size="small" disabled={row.status==='in_use'}>删除</Button></Popconfirm>},
      ]}/>
    </Card>
    <div className="mailbox-pool-links"><Card size="small" title="私有域名邮箱"><Typography.Paragraph type="secondary">{cfg.private_mailbox_domain||'未配置域名'}，创建任务时选择“私有域名邮箱池”。</Typography.Paragraph>{cfg.private_mailbox_api_url?<Button href={cfg.private_mailbox_api_url} target="_blank" rel="noopener noreferrer">管理域名邮箱</Button>:<Link to="/settings"><Button>配置域名邮箱</Button></Link>}</Card><Card size="small" title="iCloud 隐私邮箱"><Typography.Paragraph type="secondary">管理主号和隐私地址，也可导出“邮箱＋邮件 URL”后批量导入本池。</Typography.Paragraph><Link to="/icloud"><Button>管理 iCloud 邮箱</Button></Link></Card></div>
    <Modal title={mode==='single'?'添加注册邮箱':'批量导入注册邮箱'} open={!!mode} onCancel={()=>{if(!saving)setMode(null)}} onOk={()=>void add().catch(()=>{})} confirmLoading={saving} okText={mode==='single'?'添加到邮箱池':'导入到邮箱池'} maskClosable={!saving}>
      <Alert showIcon type="info" message="支持微软 OAuth 邮箱，或任意域名的邮箱＋可读取验证码的收件 URL。" style={{marginBottom:16}}/>
      {mode==='single'?<><Select aria-label="添加邮箱的收码方式" value={format} onChange={setFormat} style={{width:'100%',marginBottom:16}} options={[{value:'mailapi_url',label:'邮箱＋收件 URL（含 iCloud 邮件链接）'},{value:'microsoft_oauth',label:'Outlook / Hotmail OAuth'}]}/><Form form={form} layout="vertical"><Form.Item name="email" label="邮箱地址" rules={[{required:true,type:'email',message:'请输入有效邮箱地址'}]}><Input placeholder="name@example.com" autoComplete="off"/></Form.Item>{format==='mailapi_url'?<Form.Item name="mailapi_url" label="收件 URL" rules={[{required:true,type:'url',message:'请输入有效收件 URL'}]} extra="应能直接返回该邮箱的邮件或验证码；可使用 iCloud 导出的邮件 URL。"><Input.Password autoComplete="off" placeholder="https://mail.example.com/m/…"/></Form.Item>:<><Form.Item name="password" label="邮箱密码" rules={[{required:true}]}><Input.Password autoComplete="new-password"/></Form.Item><Form.Item name="client_id" label="OAuth Client ID" rules={[{required:true}]}><Input autoComplete="off"/></Form.Item><Form.Item name="refresh_token" label="Refresh Token" rules={[{required:true}]}><Input.Password autoComplete="off"/></Form.Item></>}</Form></>:<><Typography.Paragraph type="secondary">每行一条，使用 ---- 分隔，自动识别两种格式。</Typography.Paragraph><Input.TextArea rows={8} value={content} onChange={event=>setContent(event.target.value)} placeholder={'user@example.com----https://mail.example.com/api/v1/code?key=...\n邮箱----密码----client_id----refresh_token'} style={{fontFamily:'monospace'}}/></>}
      {errors.length>0&&<Alert type="error" showIcon message="部分资料未能导入" description={<div style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{errors.join('\n')}</div>}/>}
    </Modal>
  </div>
}
