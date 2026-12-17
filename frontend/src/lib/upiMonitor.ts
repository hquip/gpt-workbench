import type { UPILinkWatch } from '@/api/protocolPayments'

export const upiLinkLabels:Record<string,string>={pending:'等待首次检查',unknown:'状态待确认',waiting:'等待客户授权',authorized:'客户已授权',failed:'渠道已拒绝',cancelled:'已取消',expired:'指引页已到期'}
export const upiSubscriptionLabels:Record<string,string>={unknown:'订阅未确认',plus_active:'Plus 生效',subscription_active:'已订阅，套餐待确认',free:'Free'}
export const upiErrorLabels:Record<string,string>={token_invalid:'访问凭据已失效，不能据此判断订阅',no_access_token:'账号缺少 AT',account_missing:'账号已删除',proxy_missing:'缺少监测代理',monitor_proxy_missing:'缺少监测代理',transport_unavailable:'本次连接失败，保留上次结果',instructions_payload_missing:'未能读到状态数据',monitor_timeout:'本次读取超时',check_unavailable:'未能确认订阅',account_unavailable:'官方账号接口拒绝访问',redirect_not_allowed:'指引页跳转地址无法确认',monitor_unavailable:'本次检查未完成'}

export function upiCountdown(watch:UPILinkWatch,now:number):string {
  if(watch.state==='authorized')return '已授权'
  if(watch.state==='cancelled'||watch.state==='failed')return '已结束'
  if(watch.state==='expired')return '指引页已到期'
  if(!watch.expires_at)return '官方未提供有效期'
  const left=Math.ceil(watch.expires_at-now)
  if(left<=0)return '已到期，等待核验'
  const h=Math.floor(left/3600),m=Math.floor((left%3600)/60),s=left%60
  return (h?h.toString().padStart(2,'0')+':':'')+m.toString().padStart(2,'0')+':'+s.toString().padStart(2,'0')
}
