import { useEffect,useMemo,useState } from 'react'
import { Alert,Button,Form,Select,Space,Typography } from 'antd'
import type { FormInstance } from 'antd'
import { Link } from 'react-router-dom'
import { apiFetch } from '@/lib/utils'

export function RegistrationMailboxSelect({form}:{form:FormInstance}){
  const provider=Form.useWatch('mail_provider',{form,preserve:true})||'private_mailbox'
  const source=Form.useWatch('mail_import_source',{form,preserve:true})||'outlook'
  const domain=Form.useWatch('private_mailbox_domain',{form,preserve:true})||''
  const ids: number[]=Form.useWatch('mailbox_pool_ids',{form,preserve:true})||[]
  const count=Number(Form.useWatch('count',form)||1)
  const [stats,setStats]=useState<any>({});const [rows,setRows]=useState<any[]>([])
  const [total,setTotal]=useState(0);const [loading,setLoading]=useState(false);const [error,setError]=useState('')
  const [search,setSearch]=useState('');const [version,setVersion]=useState(0)
  const isPool=['mail_import','microsoft','outlook'].includes(provider)&&source!=='applemail'
  const value=['mail_import','microsoft','outlook'].includes(provider)?'pool:'+(source==='hotmail'?'outlook':source):provider==='applemail'?'pool:applemail':provider
  useEffect(()=>{
    let live=true
    apiFetch('/mail-imports/pool').then(data=>{if(live)setStats(data.available_by_kind||{})}).catch(()=>{})
    return()=>{live=false}
  },[version])
  useEffect(()=>{
    if(!isPool){setRows([]);return}
    let live=true;setLoading(true);setError('')
    const timer=setTimeout(()=>{
      const params=new URLSearchParams({kind:source==='mailapi'?'mailapi_url':'microsoft_oauth',status:'available',page_size:'100',email:search})
      apiFetch('/mail-imports/pool?'+params).then(data=>{if(live){setRows(data.items);setTotal(data.total)}})
        .catch(e=>{if(live){setError(e.message||'邮箱池读取失败');setRows([])}})
        .finally(()=>{if(live)setLoading(false)})
    },200)
    return()=>{live=false;clearTimeout(timer)}
  },[isPool,source,search,version])
  const options=useMemo(()=>[
    {label:'已添加的邮箱',options:[
      {value:'pool:outlook',label:`注册邮箱池 · Outlook / Hotmail（可用 ${stats.microsoft_oauth??'…'}）`},
      {value:'pool:mailapi',label:`注册邮箱池 · 邮箱＋收件 URL（可用 ${stats.mailapi_url??'…'}）`},
      {value:'pool:applemail',label:'AppleMail / 小苹果导入池'},
    ]},
    {label:'在线邮箱服务',options:[{value:'private_mailbox',label:'私有域名邮箱池'+(domain?' · '+domain:'')},
      ...[['luckmail','LuckMail'],['moemail','MoeMail'],['tempmail_lol','TempMail.lol'],['skymail','SkyMail'],['cloudmail','CloudMail'],['maliapi','YYDS Mail / MaliAPI'],['gptmail','GPTMail'],['opentrashmail','OpenTrashMail'],['duckmail','DuckMail'],['freemail','Freemail'],['laoudo','Laoudo'],['cfworker','CF Worker']].map(([key,label])=>({value:key,label}))]},
  ],[stats,domain])
  const choose=(next:string)=>{
    if(next.startsWith('pool:'))form.setFieldsValue({mail_provider:'mail_import',mail_import_source:next.slice(5),mailbox_pool_ids:[]})
    else form.setFieldsValue({mail_provider:next,mailbox_pool_ids:[]})
    setSearch('')
  }
  return <div className="registration-mailbox-picker">
    <Form.Item label="注册邮箱来源" extra={<Link to="/mailboxes">添加或管理注册邮箱池</Link>} style={{marginBottom:14}}>
      <Select aria-label="注册邮箱来源" value={value} onChange={choose} options={options} style={{width:'100%'}}/>
    </Form.Item>
    {isPool&&<>
      <Form.Item name="mailbox_pool_ids" label="选择注册邮箱" extra="留空自动领取所选类型的可用邮箱；也可指定一个或多个邮箱，任务只从所选地址中领取。" style={{marginBottom:12}}>
        <Select aria-label="选择注册邮箱" mode="multiple" allowClear showSearch filterOption={false} onSearch={setSearch} loading={loading} placeholder={loading?'正在读取邮箱池…':total?'自动领取，或选择具体邮箱':'该类型暂无可用邮箱，请先添加'} options={rows.map(row=>({value:row.id,label:row.email}))} maxTagCount="responsive" notFoundContent={loading?'读取中…':'没有匹配的可用邮箱'}/>
      </Form.Item>
      <Space wrap><Typography.Text type="secondary">{error||`匹配可用邮箱 ${total} 个${total>100?'，输入邮箱可搜索更多':''}`}</Typography.Text><Button size="small" type="link" onClick={()=>setVersion(n=>n+1)}>刷新邮箱池</Button><Link to="/mailboxes">添加邮箱</Link></Space>
      {ids.length>0&&count>ids.length&&<Alert type="warning" showIcon message={`已选 ${ids.length} 个邮箱，注册数量为 ${count}；请减少注册数量或补选邮箱。`} style={{marginTop:10}}/>}
    </>}
    {!isPool&&<Typography.Text type="secondary">该来源的连接参数在下方“邮箱配置”中设置。</Typography.Text>}
  </div>
}
