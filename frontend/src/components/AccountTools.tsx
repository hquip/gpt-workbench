import { useEffect, useState } from 'react'
import { Alert, App, Button, Drawer, Dropdown, Modal, Space, Tag, Tooltip, Typography } from 'antd'
import { CopyOutlined, LinkOutlined } from '@ant-design/icons'
import { apiFetch } from '@/lib/utils'

const dateLabel=(raw:any)=>{
  const value=typeof raw==='number'?(raw<1e12?raw*1000:raw):raw
  const date=new Date(value)
  return Number.isNaN(date.getTime())?'未提供':date.toLocaleString()
}

export function AccountQuickTools({account,onMailbox,onRefresh,compact=false}:{account:any;onMailbox:()=>void;onRefresh:()=>void;compact?:boolean}) {
  const {message}=App.useApp()
  const [busy,setBusy]=useState('')
  const [totpOpen, setTotpOpen] = useState(false)
  const [totp, setTotp] = useState<{ accountId: number; code: string; expiresAt: number }>()
  const [totpNow, setTotpNow] = useState(0)
  const [totpLoading, setTotpLoading] = useState(false)
  const [totpError, setTotpError] = useState('')
  const [totpReload, setTotpReload] = useState(0)
  const accountId = account.id

  useEffect(() => {
    if (!totpOpen) return

    const controller = new AbortController()
    let hideTimer: number | undefined
    let refreshTimer: number | undefined
    const updateClock = () => setTotpNow(performance.now())
    const clockTimer = window.setInterval(updateClock, 250)

    const loadCode = async () => {
      setTotp(undefined)
      setTotpError('')
      setTotpLoading(true)
      const startedAt = performance.now()
      try {
        const data = await apiFetch('/accounts/' + accountId + '/totp', {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (controller.signal.aborted) return
        if (!data.available) throw new Error(data.message || '2FA 验证码不可用')

        const receivedAt = performance.now()
        const remaining = (data.valid_until - data.server_time) * 1000
        if (typeof data.code !== 'string' || !/^\d{6}$/.test(data.code) || !(remaining > 0 && remaining <= 30000)) {
          throw new Error('2FA 验证码响应无效，请重新获取')
        }

        // Hide the code at the earliest possible expiry and fetch after the server's window has ended.
        const expiresAt = startedAt + remaining
        setTotpNow(receivedAt)
        if (expiresAt > receivedAt) {
          setTotp({ accountId, code: data.code, expiresAt })
          hideTimer = window.setTimeout(updateClock, Math.ceil(expiresAt - receivedAt))
        }
        refreshTimer = window.setTimeout(loadCode, Math.ceil(remaining) + 50)
      } catch (error) {
        if (!controller.signal.aborted) {
          setTotpError(error instanceof Error ? error.message : '2FA 读取失败')
        }
      } finally {
        if (!controller.signal.aborted) setTotpLoading(false)
      }
    }

    void loadCode()
    return () => {
      controller.abort()
      window.clearInterval(clockTimer)
      window.clearTimeout(hideTimer)
      window.clearTimeout(refreshTimer)
    }
  }, [accountId, account.extra?.totp_secret, totpOpen, totpReload])

  const seconds = totp && totp.accountId === accountId
    ? Math.ceil((totp.expiresAt - totpNow) / 1000)
    : 0
  const activeCode = seconds > 0 ? totp?.code : undefined
  const copyTotp = async () => {
    if (!totp || !activeCode || performance.now() >= totp.expiresAt) {
      setTotpNow(performance.now())
      return
    }
    try {
      await navigator.clipboard.writeText(activeCode)
      message.success('2FA 验证码已复制')
    } catch {
      message.error('复制失败')
    }
  }
  const copyLink=async()=>{
    try{await navigator.clipboard.writeText(location.origin+'/accounts/chatgpt?mailbox='+account.id);message.success('邮箱链接已复制，管理员登录后可查看')}
    catch{message.error('复制失败')}
  }
  const inspect=async()=>{
    setBusy('inspect')
    try{await apiFetch('/accounts/'+account.id+'/inspect',{method:'POST'});message.success('账号检测已启动');onRefresh()}
    catch(e){message.error(e instanceof Error?e.message:'检测失败')}
    finally{setBusy('')}
  }
  return <>
    <Space wrap size={4} style={{marginTop:compact?0:6}}>
      <Button size="small" onClick={copyLink}>复制邮箱链接</Button>
      <Button size="small" onClick={onMailbox}>邮箱验证码</Button>
      <Button size="small" onClick={() => setTotpOpen(true)}>2FA 验证码</Button>
      {!compact&&<Button size="small" onClick={inspect} loading={busy==='inspect'||account.extra?.last_inspection?.state==='pending'}>检测账号</Button>}
    </Space>
    <Modal
      title="当前 2FA 验证码"
      open={totpOpen}
      onCancel={() => {
        setTotpOpen(false)
        setTotp(undefined)
        setTotpError('')
      }}
      footer={<Button onClick={() => setTotpReload(value => value + 1)} loading={totpLoading}>重新获取</Button>}
    >
      <Space direction="vertical">
        <Typography.Text>{account.email}</Typography.Text>
        {totpError ? <Alert type="warning" showIcon message={totpError}/> : activeCode ? (
          <Space>
            <Typography.Text style={{fontSize:30,letterSpacing:5,fontFamily:'monospace'}}>{activeCode}</Typography.Text>
            <Button size="small" icon={<CopyOutlined/>} onClick={copyTotp}>复制</Button>
            <Tag color="green">剩余 {seconds} 秒</Tag>
          </Space>
        ) : <Typography.Text type="secondary">正在获取新验证码…</Typography.Text>}
      </Space>
    </Modal>
  </>
}

export function AccountIdentityCell({account,onMailbox,onRefresh}:{account:any;onMailbox:()=>void;onRefresh:()=>void}) {
  const identity=account.display||{}
  return <div className="account-identity">
    <div className="account-identity-top">
      <Typography.Text className="account-address" strong ellipsis={{tooltip:account.email}} copyable={{text:account.email}}>{account.email}</Typography.Text>
      <AccountQuickTools account={account} onMailbox={onMailbox} onRefresh={onRefresh} compact/>
    </div>
    <Typography.Text type="secondary" className="account-identity-note" ellipsis={{tooltip:true}}>
      {[identity.name,identity.primary_email?'主邮箱：'+identity.primary_email:''].filter(Boolean).join(' · ')||'账号 #'+account.id}
    </Typography.Text>
  </div>
}

export function AccountRegistrationCell({account}:{account:any}) {
  const extra=account.extra||{}
  const providerLabels:Record<string,string>={private_mailbox:'私有域名邮箱',outlook:'Outlook',icloud:'iCloud',icloud_relay:'iCloud',generic_api:'generic_api'}
  const source=extra.source==='bai2api'?'中转站导入':extra.chatgpt_token_source==='register'?'协议注册':extra.chatgpt_token_source||'导入账号'
  const flow=extra.chatgpt_register_flow
  return <Space direction="vertical" size={3}>
    <Typography.Text>{source}</Typography.Text>
    {extra.mail_provider&&<Typography.Text type="secondary">{providerLabels[extra.mail_provider]||extra.mail_provider}</Typography.Text>}
    {flow&&flow!=='email'&&<Tag>{flow==='phone'?'手机注册':flow==='phone_with_email'?'手机＋邮箱':flow}</Tag>}
  </Space>
}

export function AccountMailboxDrawer({id,onClose}:{id?:number;onClose:()=>void}) {
  const [data,setData]=useState<any>()
  const [loading,setLoading]=useState(false)
  const [error,setError]=useState('')
  const [reload,setReload]=useState(0)
  useEffect(()=>{
    let current=true;setData(undefined);setError('')
    if(!id)return
    setLoading(true)
    apiFetch('/accounts/'+id+'/mailbox').then(value=>{if(current)setData(value)}).catch(e=>{if(current)setError(e.message||'读取失败')}).finally(()=>{if(current)setLoading(false)})
    return()=>{current=false}
  },[id,reload])
  return <Drawer title="邮箱与验证码" open={!!id} onClose={onClose} width={460} extra={<Button loading={loading} onClick={()=>setReload(n=>n+1)}>刷新</Button>}>
    {error&&<Alert type="error" message={error} showIcon/>}
    {loading&&<Typography.Text type="secondary">正在读取邮箱…</Typography.Text>}
    {data&&<Space direction="vertical" size={16} style={{width:'100%'}}>
      <Typography.Text copyable>{data.email}</Typography.Text>
      <Alert type={data.available?'info':'warning'} message={data.message} showIcon/>
      {data.available&&<>
        <Typography.Text type="secondary">最新收到的验证码</Typography.Text>
        {data.code?<Typography.Text copyable style={{fontSize:30,letterSpacing:5,fontFamily:'monospace'}}>{data.code}</Typography.Text>:<Typography.Text>暂无验证码邮件</Typography.Text>}
        {data.subject&&<Typography.Text>{data.subject}</Typography.Text>}
        {data.received_at&&<Typography.Text type="secondary">收信时间：{new Date(data.received_at.includes('T')?data.received_at:data.received_at.replace(' ','T')+'Z').toLocaleString()}</Typography.Text>}
      </>}
    </Space>}
  </Drawer>
}

export function AccountNetworkCell({account}:{account:any}) {
  const registration=account.extra?.registration_network || {}
  const current=account.extra?.inspection_network || {}
  const name=(country:string)=>{try{return new Intl.DisplayNames(['zh-CN'],{type:'region'}).of(country)||country}catch{return country}}
  const show=(value:any)=><><div>{value.country?name(value.country):'国家未确认'}</div><Typography.Text type="secondary" style={{fontFamily:'monospace',fontSize:12}} copyable={value.ip?{text:value.ip}:false}>{value.ip||'IP 未记录'}</Typography.Text></>
  return <Space direction="vertical" size={5}>
    {registration.ip?show(registration):<Typography.Text type="secondary">注册出口未记录</Typography.Text>}
    {current.ip&&<div><Typography.Text type="secondary" style={{fontSize:11}}>本次检测出口</Typography.Text>{show(current)}</div>}
  </Space>
}

export function AccountSubscriptionCell({account}:{account:any}) {
  const check=account.plusCheck || {};const attempt=account.extra?.plus_check_attempt
  const teamCheck=account.teamCheck || account.extra?.team_check || {};const teamAttempt=account.extra?.team_check_attempt
  const teamInvite=account.extra?.team_invite || {}
  const labels:Record<string,string>={trial_eligible:'Plus 免费试用 1 个月',plus_active:'订阅已生效',free:'Free',banned:'账号已停用',token_invalid:'凭据失效'}
  const teamLabels:Record<string,string>={team_eligible:'Team 免费 1 个月',not_eligible:'Team 不可领',banned:'Team: 已停用',token_invalid:'Team: 凭据失效'}
  const teamColor=teamCheck.status==='team_eligible'?'cyan':teamCheck.status==='banned'?'error':teamCheck.status==='token_invalid'?'warning':'default'
  const teamReason=teamCheck.reason_label||teamCheck.ineligibility_reason||''
  const teamTipParts=[teamReason?`原因：${teamReason}`:'',typeof teamCheck.redeemed==='boolean'?`已兑换：${teamCheck.redeemed?'是':'否'}`:''].filter(Boolean)
  const rawPlan=check.plan||teamCheck.plan||account.chatgptLocal?.subscription?.plan
  const plan=teamInvite.ok&&(!rawPlan||rawPlan==='unknown'||rawPlan==='free')?(teamInvite.plan_type||'team'):rawPlan
  const latestCheckedAt=[check.checked_at,teamCheck.checked_at].filter(Boolean).sort().pop()
  return <Space direction="vertical" size={4}>
    <Space size={4} wrap>
      <Tag className={check.status==='trial_eligible'?'account-trial-badge':''} color={check.status==='trial_eligible'?'green':check.status==='plus_active'?'blue':'default'}>{labels[check.status]||'Plus 未检测'}</Tag>
      {teamCheck.status?(
        teamTipParts.length>0
          ?<Tooltip title={teamTipParts.join(' · ')}><Tag color={teamColor}>{teamLabels[teamCheck.status]||teamCheck.status}</Tag></Tooltip>
          :<Tag color={teamColor}>{teamLabels[teamCheck.status]||teamCheck.status}</Tag>
      ):<Tag color="default">Team 未检测</Tag>}
      {teamInvite.ok&&<Tooltip title={teamInvite.message||teamInvite.invite_url||'已加入 Team 空间'}><Tag color="purple">{`Team 空间: ${teamInvite.workspace_name||teamInvite.invite_token||'已加入'}`}</Tag></Tooltip>}
    </Space>
    <Typography.Text type="secondary">当前套餐：{plan&&plan!=='unknown'?plan:'未确认'}</Typography.Text>
    {check.status==='trial_eligible'&&<Typography.Text type="secondary">Plus 符合资格，尚未开通</Typography.Text>}
    {check.status==='free'&&<Typography.Text type="secondary">Plus 优惠：本次无优惠</Typography.Text>}
    {teamCheck.status==='team_eligible'&&<Typography.Text type="success">Team 符合首月免费资格</Typography.Text>}
    {teamCheck.status==='not_eligible'&&teamReason&&<Typography.Text type="secondary">Team：{teamReason}</Typography.Text>}
    <Typography.Text type="secondary">{check.auto_renew===true?'自动续费':check.auto_renew===false?'不自动续费':'续费状态未确认'}</Typography.Text>
    {check.expires_at&&<Typography.Text type="secondary">订阅到期：{dateLabel(check.expires_at)}</Typography.Text>}
    {latestCheckedAt&&<Typography.Text type="secondary" style={{fontSize:11}}>检测：{new Date(latestCheckedAt).toLocaleString()}</Typography.Text>}
    {attempt&&(!check.checked_at||attempt.checked_at>check.checked_at)&&<Typography.Text type="warning">{check.checked_at?'Plus 检测受阻，保留此前结论':'Plus 检测未完成，请检查代理后重试'}</Typography.Text>}
    {teamAttempt&&(!teamCheck.checked_at||teamAttempt.checked_at>teamCheck.checked_at)&&<Typography.Text type="warning">{teamCheck.checked_at?'Team 检测受阻，保留此前结论':(teamAttempt.message||'Team 检测未完成，请检查代理后重试')}</Typography.Text>}
    {!teamInvite.ok&&teamInvite.status&&<Tooltip title={teamInvite.message||teamInvite.status}><Typography.Text type="warning" style={{fontSize:11}}>Team 加空间失败：{teamInvite.message||teamInvite.status}</Typography.Text></Tooltip>}
    {account.extra?.last_inspection?.state==='failed'&&<Typography.Text type="warning">{account.extra.last_inspection.message||'账号检测未完成'}</Typography.Text>}
  </Space>
}

export function AccountCredentialsCell({account,onRefresh}:{account:any;onRefresh?:()=>void}) {
  const {message}=App.useApp()
  const [checking,setChecking]=useState(false)
  const extra=account.extra||{};const token=extra.access_token||account.token;const rt=extra.refresh_token||extra.refreshToken||extra.oauth_refresh_token
  const auth=account.chatgptLocal?.auth||{}
  const labels:Record<string,string>={access_token_valid:'正常',unauthorized:'凭据失效',access_token_invalidated:'AT 已撤销',access_token_expired:'AT 已到期',account_deactivated:'已停用',permission_denied:'访问受限',probe_failed:'检测受阻',missing_access_token:'缺少 AT'}
  const values:Record<string,string>={at:token||'',rt:rt||'',cookie:typeof extra.cookies==='string'?extra.cookies:'',all:JSON.stringify({email:account.email,password:account.password||'',access_token:token||'',refresh_token:rt||'',id_token:extra.id_token||'',session_token:extra.session_token||'',totp_secret:extra.totp_secret||''},null,2)}
  const copy=async(key:string)=>{try{await navigator.clipboard.writeText(values[key]);message.success('凭据已复制')}catch{message.error('复制失败')}}
  const inspect=async()=>{
    setChecking(true)
    try{await apiFetch('/accounts/'+account.id+'/inspect',{method:'POST'});onRefresh?.()}
    catch(e){message.error(e instanceof Error?e.message:'检测失败')}
    finally{setChecking(false)}
  }
  let expires=''
  try{const value=JSON.parse(atob(token.split('.')[1].replace(/-/g,'+').replace(/_/g,'/')));if(value.exp)expires=new Date(value.exp*1000).toLocaleString()}catch{/* opaque token */}
  return <Space direction="vertical" size={4}>
    <Dropdown menu={{items:[{key:'at',label:'复制 AT',disabled:!token},{key:'rt',label:'复制 RT',disabled:!rt},{key:'cookie',label:'复制 Cookie',disabled:!values.cookie},{key:'all',label:'复制全部凭据（JSON）'}],onClick:({key})=>void copy(key)}} trigger={['click']}>
      <Button size="small" icon={<CopyOutlined/>}>复制凭据</Button>
    </Dropdown>
    <Tooltip title={auth.message||'点击重新检测账号'}><Button type="text" size="small" onClick={inspect} loading={checking||extra.last_inspection?.state==='pending'} style={{padding:0,height:'auto',fontSize:12,color:auth.state==='access_token_valid'?'var(--success)':'var(--text-secondary)'}}>查活：{labels[auth.state]||'未检测'}</Button></Tooltip>
    <Typography.Text type="secondary" style={{fontSize:11}}>AT {token?'有':'无'} · RT {rt?'有':'无'}</Typography.Text>
    {expires&&<Tooltip title={'AT 到期：'+expires}><Typography.Text type="secondary" style={{fontSize:11}}>有效期详情</Typography.Text></Tooltip>}
  </Space>
}

const countryName=(country:string)=>{try{return new Intl.DisplayNames(['zh-CN'],{type:'region'}).of(country)||country}catch{return country}}

export function AccountPaymentCell({account}:{account:any}) {
  const {message}=App.useApp()
  const payment=account.display?.payment||{}
  const hasPayment=Object.keys(payment).length>0
  const stored=hasPayment?(payment.url||''):(account.cashier_url||account.extra?.cashier_url||'')
  let url=''
  try{const parsed=new URL(stored);if(parsed.protocol==='https:'&&!parsed.username&&!parsed.password)url=stored}catch{/* No saved HTTPS link */}
  const mode=hasPayment?payment.checkout_mode:account.extra?.checkout_mode
  const country=payment.billing_country
  const state=payment.state
  const methods=Array.isArray(payment.payment_method_types)?payment.payment_method_types:[]
  const trial=account.plusCheck?.status==='trial_eligible'
  const states:Record<string,string>={saved:'有',pending:'待检测',waiting:'待支付',processing:'处理中',authorized:'已授权',paid:'已支付',expired:'已过期',failed:'失败',cancelled:'已取消',unknown:'状态待确认'}
  const teamCheckout=account.extra?.team_checkout||{}
  let teamUrl=''
  try{const parsed=new URL(teamCheckout.url||'');if(parsed.protocol==='https:'&&!parsed.username&&!parsed.password)teamUrl=teamCheckout.url}catch{/* No saved Team HTTPS link */}
  const copyText=async(target:string,label:string)=>{try{await navigator.clipboard.writeText(target);message.success(label)}catch{message.error('复制失败')}}
  const tags=[...new Set([mode==='oaics'?'OAI':mode==='cs'?'CS':mode==='cpmt'?'CPMT':'',...methods].filter(Boolean))]
  return <div className="account-payment-cell">
    {trial&&<Tag color="cyan">Free(Plus试用)</Tag>}
    {teamUrl&&<div style={{display:'flex',flexDirection:'column',gap:4}}>
      <Space size={4} wrap>
        <Tag color={teamCheckout.promo_campaign_id?'green':'blue'}>{teamCheckout.promo_campaign_id?'Team 免费长链':'Team 长链'}</Tag>
        {teamCheckout.checkout_ui_mode&&<Tag>{teamCheckout.checkout_ui_mode}</Tag>}
        {teamCheckout.country&&<Tag color="gold">{teamCheckout.country}/{teamCheckout.currency||'USD'}</Tag>}
      </Space>
      <Space size={3}>
        <Button size="small" type="text" icon={<CopyOutlined/>} aria-label="复制 Team 长链" onClick={()=>void copyText(teamUrl,'Team 长链已复制')}>复制Team链</Button>
        <Button size="small" type="text" icon={<LinkOutlined/>} href={teamUrl} target="_blank" rel="noopener noreferrer" aria-label="打开 Team 长链"/>
      </Space>
    </div>}
    {!teamUrl&&teamCheckout.error&&<Tooltip title={teamCheckout.error}><Typography.Text type="warning" style={{fontSize:11}}>Team 提链失败</Typography.Text></Tooltip>}
    {(!teamUrl||url!==teamUrl)&&<>
      <div className="account-payment-badges">
        {url?<Tag color={state==='expired'||state==='failed'?'default':'cyan'}>{states[state]||'有（未检测）'}</Tag>:(!teamUrl&&<Typography.Text type="secondary">{account.display?.payment_unavailable?'读取失败':'未生成链接'}</Typography.Text>)}
        {country&&<Tag color="gold" title={'提链任务的账单国家：'+countryName(country)}>{country}</Tag>}
      </div>
      {tags.length>0&&<div className="account-method-tags">{tags.map(tag=><Tag key={tag} title={tag==='OAI'?'官方托管 Checkout（OAICS）':tag==='CS'?'Stripe Checkout':tag==='link'?'Stripe Link（本次 Checkout 返回）':'本次 Checkout 实际返回的支付方式'}>{tag}</Tag>)}</div>}
      {url&&<Space size={3}><Button size="small" type="text" icon={<CopyOutlined/>} aria-label="复制试用链接" onClick={()=>void copyText(url,'链接已复制')}/><Button size="small" type="text" icon={<LinkOutlined/>} href={url} target="_blank" rel="noopener noreferrer" aria-label="打开试用链接" disabled={state==='expired'}/></Space>}
      {payment.expires_at&&<Typography.Text type="secondary" style={{fontSize:11}}>到期：{dateLabel(payment.expires_at)}</Typography.Text>}
    </>}
  </div>
}
