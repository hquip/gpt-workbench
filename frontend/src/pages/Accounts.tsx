import { RegistrationAutoLink } from '@/components/RegistrationAutoLink'
import { PageHeader } from '@/components/Workspace'
import { useEffect, useState, useCallback } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { AccountQuickTools, AccountMailboxDrawer, AccountNetworkCell, AccountSubscriptionCell, AccountCredentialsCell, AccountIdentityCell, AccountRegistrationCell, AccountPaymentCell } from '@/components/AccountTools'
import {
  Table,
  Button,
  Input,
  InputNumber,
  Select,
  Tag,
  Tooltip,
  Space,
  Modal,
  Form,
  message,
  Popconfirm,
  Dropdown,
  Typography,
  Alert,
  DatePicker,
  Switch,
  theme,
} from 'antd'
import type { MenuProps } from 'antd'
import {
  ReloadOutlined,
  CopyOutlined,
  LinkOutlined,
  PlusOutlined,
  DownloadOutlined,
  UploadOutlined,
  MoreOutlined,
  DeleteOutlined,
  SyncOutlined,
  KeyOutlined,
  SendOutlined,
} from '@ant-design/icons'
import { AccountExportModal } from '@/components/AccountExportModal'
import { CockpitToolsPushModal, type CockpitToolsPushTarget } from '@/components/CockpitToolsPushModal'
import { ChatGPTBind2faSwitch } from '@/components/ChatGPTBind2faSwitch'
import { ChatGPTRegisterFlowSelect } from '@/components/ChatGPTRegisterFlowSelect'
import { RegistrationMailboxSelect } from '@/components/RegistrationMailboxSelect'
import { normalizeMailImportSource,resolveEffectiveMailProvider } from '@/lib/mailImport'
import { ChatGPTRegistrationModeSwitch } from '@/components/ChatGPTRegistrationModeSwitch'
import { TaskLogPanel } from '@/components/TaskLogPanel'
import type { TaskKind } from '@/components/TaskLogPanel'
import { PaymentOperationDrawer } from '@/components/payments/PaymentOperationDrawer'
import { usePersistentChatGPTBind2fa } from '@/hooks/usePersistentChatGPTBind2fa'
import { usePersistentChatGPTRegisterFlow } from '@/hooks/usePersistentChatGPTRegisterFlow'
import { usePersistentChatGPTRegistrationMode } from '@/hooks/usePersistentChatGPTRegistrationMode'
import { parseBooleanConfigValue } from '@/lib/configValueParsers'
import { buildChatGPTRegistrationRequestAdapter } from '@/lib/chatgptRegistrationRequestAdapter'
import { apiFetch } from '@/lib/utils'
import { normalizeExecutorForPlatform, getPlatformLabel } from '@/lib/platforms'
import {
  DEFAULT_REGISTER_RETRY_TIMES,
  normalizeRegisterRetryTimes,
} from '@/lib/registerRetry'

const { Text } = Typography

const STATUS_COLORS: Record<string, string> = {
  registered: 'default',
  trial: 'success',
  subscribed: 'success',
  expired: 'warning',
  invalid: 'error',
}

// 纯前端动作，不发请求，所以不和后端的 action id 抢命名空间
const COPY_TOTP_ACTION_ID = '__copy_totp_secret'

// 这些动作要跑几十秒的协议链（还可能停下来等一封验证码），同步等只能看见一个
// 转圈。改走后台任务，和注册一样用日志弹窗把每一步显示出来。
const TASK_BACKED_ACTIONS: Record<
  string,
  { endpoint: string; kind: TaskKind; body: (accountId: number) => Record<string, unknown> }
> = {
  account_login: {
    endpoint: '/tasks/account-login',
    kind: 'account_login',
    body: (accountId) => ({ account_ids: [accountId] }),
  },
  rotate_2fa: {
    endpoint: '/tasks/rotate-2fa',
    kind: 'rotate_2fa',
    body: (accountId) => ({ account_ids: [accountId] }),
  },
  backfill_refresh_token: {
    endpoint: '/tasks/backfill-rt',
    kind: 'backfill_rt',
    body: (accountId) => ({ account_ids: [accountId], only_missing_rt: false, delay_seconds: 0 }),
  },
  bind_2fa: {
    endpoint: '/tasks/bind-2fa',
    kind: 'bind_2fa',
    body: (accountId) => ({ account_ids: [accountId], only_missing_2fa: false, delay_seconds: 0 }),
  },
}

function parseExtraJson(raw: string | undefined) {
  if (!raw) return {}
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

function normalizeAccount(account: any) {
  const extra = parseExtraJson(account.extra_json)
  const syncStatuses = extra.sync_statuses && typeof extra.sync_statuses === 'object' ? extra.sync_statuses : {}
  const cpaSync = syncStatuses.cpa && typeof syncStatuses.cpa === 'object' ? syncStatuses.cpa : {}
  const sub2apiSync = syncStatuses.sub2api && typeof syncStatuses.sub2api === 'object' ? syncStatuses.sub2api : {}
  const cliproxySync = syncStatuses.cliproxyapi && typeof syncStatuses.cliproxyapi === 'object' ? syncStatuses.cliproxyapi : {}
  const chatgptLocal = extra.chatgpt_local && typeof extra.chatgpt_local === 'object' ? extra.chatgpt_local : {}
  const plusCheck = extra.plus_check && typeof extra.plus_check === 'object' ? extra.plus_check : {}
  const teamCheck = extra.team_check && typeof extra.team_check === 'object' ? extra.team_check : {}
  const totpSecret = String(extra.totp_secret || '')
  return {
    ...account,
    extra,
    cpaSync,
    sub2apiSync,
    cliproxySync,
    chatgptLocal,
    plusCheck,
    teamCheck,
    totpSecret,
  }
}

function formatSyncTime(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function formatCreatedAt(value?: string) {
  if (!value) return { date: '-', time: '' }
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return { date: value, time: '' }
  }
  return {
    date: date.toLocaleDateString(),
    time: date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
  }
}

function authStateMeta(state?: string) {
  switch (state) {
    case 'access_token_valid':
      return { color: 'success', label: 'AT有效' }
    case 'account_deactivated':
      return { color: 'error', label: '已失效' }
    case 'access_token_invalidated':
      return { color: 'error', label: 'AT 已撤销' }
    case 'access_token_expired':
      return { color: 'warning', label: 'AT 已到期' }
    case 'unauthorized':
      return { color: 'error', label: '未授权' }
    case 'missing_access_token':
      return { color: 'default', label: '缺少AT' }
    case 'banned_like':
      return { color: 'error', label: '疑似封禁' }
    case 'probe_failed':
      return { color: 'warning', label: '探测失败' }
    case 'permission_denied':
      return { color: 'warning', label: '资料访问受限' }
    default:
      return { color: 'default', label: '未探测' }
  }
}

function codexStateMeta(state?: string) {
  switch (state) {
    case 'usable':
      return { color: 'success', label: '可用' }
    case 'account_deactivated':
      return { color: 'error', label: '已失效' }
    case 'access_token_invalidated':
      return { color: 'error', label: 'AT失效' }
    case 'unauthorized':
      return { color: 'error', label: '未授权' }
    case 'payment_required':
      return { color: 'warning', label: '需付费/权限' }
    case 'quota_exhausted':
      return { color: 'warning', label: '额度耗尽' }
    case 'skipped_auth_invalid':
      return { color: 'default', label: '未测' }
    case 'probe_failed':
      return { color: 'warning', label: '探测失败' }
    default:
      return { color: 'default', label: '未探测' }
  }
}

const PLUS_TRIAL_FILTERS = [
  { value: 'trial_eligible', label: '可领首月免费' },
  { value: 'plus_active', label: 'Plus 生效中' },
  { value: 'free', label: 'Free' },
  { value: 'banned', label: '封号' },
  { value: 'token_invalid', label: '凭证失效' },
  { value: 'unchecked', label: '未检测' },
]

const TEAM_TRIAL_FILTERS = [
  { value: 'unchecked', label: '未检测' },
  { value: 'team_eligible', label: '可领 Team 免费' },
  { value: 'not_eligible', label: '不可领 Team 免费' },
  { value: 'banned', label: '封号' },
  { value: 'token_invalid', label: '凭证失效' },
]

function planMeta(plan?: string) {
  switch ((plan || '').toLowerCase()) {
    case 'plus':
      return { color: 'success', label: 'Plus' }
    case 'team':
      return { color: 'processing', label: 'Team' }
    case 'enterprise':
      return { color: 'processing', label: 'Enterprise' }
    case 'pro':
      return { color: 'processing', label: 'Pro' }
    case 'free':
      return { color: 'default', label: 'Free' }
    default:
      return { color: 'default', label: '未知' }
  }
}

function formatStructuredText(value?: string) {
  if (!value) return ''
  const trimmed = String(value).trim()
  if (!trimmed) return ''
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    try {
      return JSON.stringify(JSON.parse(trimmed), null, 2)
    } catch {
      return trimmed
    }
  }
  return trimmed
}

function SummaryField({
  label,
  value,
  code = false,
}: {
  label: string
  value?: string
  code?: boolean
}) {
  const { token } = theme.useToken()
  if (!value) return null

  const content = code ? formatStructuredText(value) : value
  const isBlock = code || content.length > 96 || content.includes('\n')

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: '104px minmax(0, 1fr)',
        gap: 12,
        alignItems: 'start',
      }}
    >
      <Text type="secondary" style={{ fontSize: 12, lineHeight: '20px' }}>
        {label}
      </Text>
      {isBlock ? (
        <pre
          style={{
            margin: 0,
            padding: code ? '8px 10px' : 0,
            borderRadius: code ? token.borderRadius : 0,
            border: code ? `1px solid ${token.colorBorder}` : 'none',
            background: code ? token.colorBgElevated : 'transparent',
            color: code ? token.colorText : token.colorTextSecondary,
            fontFamily: code ? 'SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace' : 'inherit',
            fontSize: 12,
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            overflowWrap: 'anywhere',
            maxHeight: code ? 160 : 'none',
            overflow: code ? 'auto' : 'visible',
          }}
        >
          {content}
        </pre>
      ) : (
        <Text style={{ display: 'block', color: token.colorTextSecondary, lineHeight: '20px' }}>
          {content}
        </Text>
      )}
    </div>
  )
}

function DetailSection({ title, children }: { title: string; children: React.ReactNode }) {
  const { token } = theme.useToken()

  return (
    <div
      style={{
        marginTop: 16,
        padding: 14,
        borderRadius: token.borderRadiusLG,
        border: `1px solid ${token.colorBorder}`,
        background: token.colorFillAlter,
      }}
    >
      <div style={{ marginBottom: 10, fontWeight: 600, color: token.colorText }}>{title}</div>
      {children}
    </div>
  )
}

function LocalProbeSummary({ probe }: { probe: any }) {
  const checkedAt = probe?.checked_at || probe?.auth?.checked_at || probe?.subscription?.checked_at || probe?.codex?.checked_at
  const auth = probe?.auth || {}
  const subscription = probe?.subscription || {}
  const codex = probe?.codex || {}

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        <Tag color={authStateMeta(auth.state).color}>认证: {authStateMeta(auth.state).label}</Tag>
        <Tag color={planMeta(subscription.plan).color}>订阅: {planMeta(subscription.plan).label}</Tag>
        <Tag color={codexStateMeta(codex.state).color}>Codex: {codexStateMeta(codex.state).label}</Tag>
      </div>
      <SummaryField label="探测时间" value={checkedAt ? formatSyncTime(checkedAt) : ''} />
      <SummaryField label="认证信息" value={auth.message} code />
      <SummaryField label="工作区套餐" value={subscription.workspace_plan_type} />
      <SummaryField label="Codex 信息" value={codex.message} code />
    </div>
  )
}

function cliproxyStateMeta(sync: any) {
  if (!sync || Object.keys(sync).length === 0) {
    return { color: 'default', label: '未同步' }
  }
  if (sync.remote_state === 'unreachable') {
    return { color: 'error', label: '不可连接' }
  }
  if (sync.remote_state === 'not_found') {
    return { color: 'default', label: '远端未发现' }
  }
  if (!sync.uploaded) {
    return { color: 'default', label: '未发现' }
  }
  if (sync.remote_state === 'usable') {
    return { color: 'success', label: '远端可用' }
  }
  if (sync.remote_state === 'account_deactivated') {
    return { color: 'error', label: '远端已失效' }
  }
  if (sync.remote_state === 'access_token_invalidated') {
    return { color: 'error', label: '远端AT失效' }
  }
  if (sync.remote_state === 'unauthorized') {
    return { color: 'error', label: '远端未授权' }
  }
  if (sync.remote_state === 'payment_required') {
    return { color: 'warning', label: '远端需付费/权限' }
  }
  if (sync.remote_state === 'quota_exhausted') {
    return { color: 'warning', label: '远端额度耗尽' }
  }
  if (sync.status === 'active') {
    return { color: 'processing', label: '远端Active' }
  }
  if (sync.status === 'refreshing') {
    return { color: 'processing', label: '远端刷新中' }
  }
  if (sync.status === 'pending') {
    return { color: 'default', label: '远端待处理' }
  }
  if (sync.status === 'error') {
    return { color: 'error', label: '远端错误' }
  }
  if (sync.status === 'disabled') {
    return { color: 'default', label: '远端禁用' }
  }
  return { color: 'default', label: '未同步' }
}

function uploadSyncMeta(sync: any) {
  if (!sync || Object.keys(sync).length === 0) {
    return { color: 'default', label: '未上传' }
  }
  if (sync.uploaded || sync.uploaded_at) {
    return { color: 'success', label: '已上传' }
  }
  if (sync.last_attempt_ok === false) {
    return { color: 'error', label: '失败' }
  }
  if (sync.last_attempt_ok === true || sync.last_attempt_at) {
    return { color: 'processing', label: '已尝试' }
  }
  return { color: 'default', label: '未上传' }
}

function uploadSyncTitle(name: string, sync: any) {
  if (!sync || Object.keys(sync).length === 0) {
    return `${name} 未上传`
  }

  const parts: string[] = []
  if (sync.uploaded_at) {
    parts.push(`成功时间: ${formatSyncTime(sync.uploaded_at)}`)
  }
  if (sync.last_attempt_at) {
    parts.push(`最近尝试: ${formatSyncTime(sync.last_attempt_at)}`)
  }
  if (sync.last_message) {
    parts.push(`结果: ${sync.last_message}`)
  }
  return parts.join('\n') || `${name} 已记录状态`
}

function CliproxySyncSummary({ sync }: { sync: any }) {
  const meta = cliproxyStateMeta(sync)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        <Tag color={meta.color}>{meta.label}</Tag>
        {sync?.status ? <Tag>{`status: ${sync.status}`}</Tag> : null}
      </div>
      <SummaryField label="状态信息" value={sync?.status_message} code />
      <SummaryField label="auth-file" value={sync?.name} />
      <SummaryField label="API URL" value={sync?.base_url} />
      <SummaryField label="同步时间" value={sync?.last_synced_at ? formatSyncTime(sync.last_synced_at) : ''} />
      <SummaryField label="远端刷新时间" value={sync?.last_refresh ? formatSyncTime(sync.last_refresh) : ''} />
      <SummaryField label="下次重试时间" value={sync?.next_retry_after ? formatSyncTime(sync.next_retry_after) : ''} />
      <SummaryField label="探测信息" value={sync?.last_probe_message} code />
    </div>
  )
}

function TotpSecretAlert({ secret }: { secret: string }) {
  return (
    <Alert
      type="warning"
      showIcon
      message="TOTP 密钥只下发这一次，服务端取不回"
      description={
        <Space direction="vertical" size={4} style={{ width: '100%' }}>
          <Text
            style={{ fontFamily: 'monospace', fontSize: 13, wordBreak: 'break-all' }}
            copyable={{ text: secret, tooltips: ['复制密钥', '已复制'] }}
          >
            {secret}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            已随账号存库，之后可在账号详情或列表的「2FA 已绑」标签上再复制。
          </Text>
        </Space>
      }
    />
  )
}

function ActionMenu({ acc, onRefresh, actions, onPushCockpitTools }: { acc: any; onRefresh: () => void; actions: any[]; onPushCockpitTools?: (account: any) => void }) {
  const [resultOpen, setResultOpen] = useState(false)
  const [resultTitle, setResultTitle] = useState('')
  const [resultStatus, setResultStatus] = useState<'success' | 'error'>('success')
  const [resultText, setResultText] = useState('')
  const [resultUrl, setResultUrl] = useState('')
  const [resultProbe, setResultProbe] = useState<any>(null)
  const [resultCliproxySync, setResultCliproxySync] = useState<any>(null)
  const [resultSecret, setResultSecret] = useState('')
  const [runningActionId, setRunningActionId] = useState<string | null>(null)
  const [taskModalTitle, setTaskModalTitle] = useState('')
  const [taskModalKind, setTaskModalKind] = useState<TaskKind>('backfill_rt')
  const [actionTaskId, setActionTaskId] = useState<string | null>(null)
  const [paymentOpen, setPaymentOpen] = useState(false)
  const [teamInviteOpen, setTeamInviteOpen] = useState(false)
  const [teamInviteLink, setTeamInviteLink] = useState('')
  const [teamInviteRequestSeat, setTeamInviteRequestSeat] = useState(false)

  const showResult = (
    title: string,
    status: 'success' | 'error',
    text: string,
    url = '',
    probe: any = null,
    cliproxySync: any = null,
    secret = '',
  ) => {
    setResultTitle(title)
    setResultStatus(status)
    setResultText(text)
    setResultUrl(url)
    setResultProbe(probe)
    setResultCliproxySync(cliproxySync)
    setResultSecret(secret)
    setResultOpen(true)
  }

  const copyResultUrl = async () => {
    if (!resultUrl) return
    try {
      await navigator.clipboard.writeText(resultUrl)
      message.success('链接已复制')
    } catch {
      message.error('复制失败')
    }
  }

  const runAsTask = async (actionId: string, actionLabel: string) => {
    const task = TASK_BACKED_ACTIONS[actionId]
    setRunningActionId(actionId)
    try {
      const result = await apiFetch(task.endpoint, {
        method: 'POST',
        body: JSON.stringify(task.body(acc.id)),
      })
      setTaskModalTitle(`${actionLabel} - ${acc.email}`)
      setTaskModalKind(task.kind)
      setActionTaskId(result.task_id)
    } catch (e) {
      const detail = e instanceof Error ? e.message : String(e)
      message.error(`${actionLabel}失败: ${detail}`)
    } finally {
      setRunningActionId(null)
    }
  }

  const handleAction = async (actionId: string, actionParams?: Record<string, unknown>) => {
    if (runningActionId) return
    const actionLabel = actions.find((item) => item.id === actionId)?.label
      || ({ account_login: '登录获取凭证', rotate_2fa: '更换 2FA' } as Record<string, string>)[actionId] || actionId
    const toastKey = `account-action:${acc?.id}:${actionId}`

    if (actionId === COPY_TOTP_ACTION_ID) {
      try {
        await navigator.clipboard.writeText(acc.totpSecret)
        message.success('2FA 密钥已复制')
      } catch {
        message.error('复制失败，请在账号详情里手动复制')
      }
      return
    }

    if (actionId === 'push_cockpit_tools') {
      onPushCockpitTools?.(acc)
      return
    }

    if (actionId === 'payment_channel_link' || actionId === 'payment_channel_pay') {
      setPaymentOpen(true)
      return
    }

    if (actionId === 'join_team_invite' && !actionParams) {
      try {
        const saved = localStorage.getItem('chatgpt_team_invite_link') || ''
        if (!teamInviteLink && saved) setTeamInviteLink(saved)
      } catch { /* ignore */ }
      setTeamInviteOpen(true)
      return
    }

    if (TASK_BACKED_ACTIONS[actionId]) {
      await runAsTask(actionId, actionLabel)
      return
    }

    setRunningActionId(actionId)
    message.loading({ content: `${actionLabel}运行中...`, key: toastKey, duration: 0 })

    try {
      const r = await apiFetch(`/actions/${acc.platform}/${acc.id}/${actionId}`, {
        method: 'POST',
        body: JSON.stringify({ params: actionParams || {} }),
      })
      if (!r.ok) {
        const data = r.data || {}
        const probe = typeof data === 'object' && data ? data.probe || null : null
        const cliproxySync = typeof data === 'object' && data ? data.sync || null : null
        message.error({ content: `${actionLabel}失败`, key: toastKey })
        showResult(actionLabel, 'error', r.error || data.message || '操作失败', '', probe, cliproxySync)
        onRefresh()
        return
      }
      const data = r.data || {}
      // 绑 2FA 只在这一次响应里下发密钥，弹窗里必须能一键复制，关掉就没了
      const secret = typeof data === 'object' && data ? String(data.totp_secret || '') : ''
      if (secret) {
        message.success({ content: data.message || `${actionLabel}完成`, key: toastKey })
        showResult(actionLabel, 'success', String(data.message || '操作成功'), '', null, null, secret)
        onRefresh()
        return
      }
      if (data.url || data.checkout_url || data.cashier_url) {
        const targetUrl = data.url || data.checkout_url || data.cashier_url
        message.success({ content: `${actionLabel}完成`, key: toastKey })
        showResult(actionLabel, 'success', '操作成功，请在弹窗中打开或复制链接。', targetUrl)
      } else {
        message.success({ content: data.message || `${actionLabel}完成`, key: toastKey })
        const probe = typeof data === 'object' && data ? data.probe || null : null
        const cliproxySync = typeof data === 'object' && data ? data.sync || null : null
        const text =
          probe || cliproxySync || data.team_invite
            ? String(data.message || '操作成功')
            : typeof data === 'string'
            ? data
            : Object.keys(data).length > 0
              ? JSON.stringify(data, null, 2)
              : '操作成功'
        showResult(actionLabel, 'success', text, '', probe, cliproxySync)
      }
      onRefresh()
    } catch (e: any) {
      const detail = e?.message ? String(e.message) : '请求失败'
      message.error({ content: detail, key: toastKey })
      showResult(actionLabel, 'error', detail)
    } finally {
      setRunningActionId(null)
    }
  }

  const menuItems: MenuProps['items'] = [
    ...(acc.platform === 'chatgpt' ? [
      { key: 'account_login', label: '登录获取凭证', disabled: Boolean(runningActionId) },
      { key: 'rotate_2fa', label: '更换 2FA', disabled: Boolean(runningActionId) },
    ] : []),
    ...(acc.totpSecret
      ? [{ key: COPY_TOTP_ACTION_ID, label: '复制 2FA 密钥' }]
      : []),
    ...actions.map((a) => ({
      key: a.id,
      label: runningActionId === a.id ? `${a.label}（运行中）` : a.label,
      disabled: Boolean(runningActionId),
    })),
    ...(acc.platform === 'chatgpt'
      ? [{ key: 'push_cockpit_tools', label: '推送到 Cockpit Tools', disabled: Boolean(runningActionId) }]
      : []),
  ]

  if (menuItems.length === 0) return null

  return (
    <>
      <Dropdown
        trigger={['click']}
        placement="bottomRight"
        autoAdjustOverflow
        menu={{
          items: menuItems,
          style: {
            maxHeight: 'min(480px, calc(100dvh - 32px))',
            overflowY: 'auto',
            overscrollBehavior: 'contain',
          },
          onClick: ({ key }) => handleAction(String(key)),
        }}
        overlayStyle={{ maxWidth: 'calc(100vw - 24px)' }}
      >
        <Button
          type="link"
          size="small"
          icon={<MoreOutlined />}
          aria-label="账号操作"
          loading={Boolean(runningActionId)}
        />
      </Dropdown>
      <Modal
        title={taskModalTitle}
        open={Boolean(actionTaskId)}
        onCancel={() => { setActionTaskId(null); onRefresh() }}
        footer={null}
        width={620}
        maskClosable={false}
      >
        {taskModalKind === 'bind_2fa' && acc.totpSecret ? (
          <div style={{ marginBottom: 12 }}>
            <TotpSecretAlert secret={acc.totpSecret} />
          </div>
        ) : null}
        {actionTaskId ? <TaskLogPanel taskId={actionTaskId} kind={taskModalKind} onDone={onRefresh} /> : null}
      </Modal>
      <Modal
        title={resultTitle}
        open={resultOpen}
        onCancel={() => setResultOpen(false)}
        footer={[
          resultUrl ? (
            <Button key="copy" onClick={copyResultUrl}>
              复制链接
            </Button>
          ) : null,
          resultUrl ? (
            <Button
              key="open"
              type="primary"
              onClick={() => window.open(resultUrl, '_blank', 'noopener,noreferrer')}
            >
              打开链接
            </Button>
          ) : null,
          <Button key="ok" type={resultUrl ? 'default' : 'primary'} onClick={() => setResultOpen(false)}>
            确定
          </Button>,
        ].filter(Boolean)}
        maskClosable={false}
      >
        <Alert
          type={resultStatus}
          showIcon
          message={resultStatus === 'success' ? '操作完成' : '操作失败'}
          style={{ marginBottom: 12 }}
        />
        {resultProbe ? (
          <div style={{ marginBottom: 12 }}>
            <LocalProbeSummary probe={resultProbe} />
          </div>
        ) : null}
        {resultCliproxySync ? (
          <div style={{ marginBottom: 12 }}>
            <CliproxySyncSummary sync={resultCliproxySync} />
          </div>
        ) : null}
        {resultSecret ? (
          <div style={{ marginBottom: 12 }}>
            <TotpSecretAlert secret={resultSecret} />
          </div>
        ) : null}
        {resultUrl ? (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Text copyable={{ text: resultUrl }} style={{ wordBreak: 'break-all' }}>
              {resultUrl}
            </Text>
          </Space>
        ) : null}
        {resultText ? (
          <pre
            style={{
              margin: 0,
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              fontFamily: 'monospace',
              fontSize: 12,
            }}
          >
            {resultText}
          </pre>
        ) : null}
      </Modal>
      <PaymentOperationDrawer
        account={acc}
        open={paymentOpen}
        onClose={() => setPaymentOpen(false)}
        onDone={onRefresh}
      />
      <Modal
        title={`加入 Team 空间 - ${acc.email}`}
        open={teamInviteOpen}
        onCancel={() => setTeamInviteOpen(false)}
        okText="立即加入"
        cancelText="取消"
        onOk={() => {
          const trimmed = teamInviteLink.trim()
          if (!trimmed) {
            message.warning('请输入 Team 邀请链接或邀请码')
            return
          }
          try { localStorage.setItem('chatgpt_team_invite_link', trimmed) } catch { /* ignore */ }
          setTeamInviteOpen(false)
          void handleAction('join_team_invite', {
            invite_link: trimmed,
            request_seat_if_full: teamInviteRequestSeat,
          })
        }}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Text type="secondary">
            输入 ChatGPT Team「通过链接邀请」生成的链接（如 https://chatgpt.com/invite#AbCd-1234）或邀请码，系统将使用当前账号凭据与代理自动接受邀请。
          </Text>
          <Input
            allowClear
            value={teamInviteLink}
            onChange={(e) => setTeamInviteLink(e.target.value)}
            placeholder="https://chatgpt.com/invite#AbCd-1234"
          />
          <Space align="center">
            <Switch checked={teamInviteRequestSeat} onChange={setTeamInviteRequestSeat} size="small" />
            <Text type="secondary" style={{ fontSize: 12 }}>席位已满时自动提交席位申请（request-seat）</Text>
          </Space>
        </Space>
      </Modal>
    </>
  )
}

export default function Accounts() {
  const { platform } = useParams<{ platform: string }>()
  const [searchParams,setSearchParams] = useSearchParams()
  const mailboxId = Number(searchParams.get('mailbox')) || undefined
  const openMailbox=(id:number)=>setSearchParams(previous=>{const next=new URLSearchParams(previous);next.set('mailbox',String(id));return next})
  const closeMailbox=()=>setSearchParams(previous=>{const next=new URLSearchParams(previous);next.delete('mailbox');return next})
  const { token } = theme.useToken()
  const [currentPlatform, setCurrentPlatform] = useState(platform || 'chatgpt')
  const [accounts, setAccounts] = useState<any[]>([])
  const [platformActions, setPlatformActions] = useState<any[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const [loading, setLoading] = useState(false)
  const [search, setSearch] = useState('')
  const [filterStatus, setFilterStatus] = useState('')
  const [filterPlusStatus, setFilterPlusStatus] = useState('')
  const [filterTeamStatus, setFilterTeamStatus] = useState('')
  const [createdAtStart, setCreatedAtStart] = useState('')
  const [createdAtEnd, setCreatedAtEnd] = useState('')
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])

  const [registerModalOpen, setRegisterModalOpen] = useState(false)
  const [addModalOpen, setAddModalOpen] = useState(false)
  const [importModalOpen, setImportModalOpen] = useState(false)
  const [exportModalOpen, setExportModalOpen] = useState(false)
  const [cockpitPushTarget, setCockpitPushTarget] = useState<CockpitToolsPushTarget | null>(null)
  const [detailModalOpen, setDetailModalOpen] = useState(false)
  const [currentAccount, setCurrentAccount] = useState<any>(null)

  const [registerForm] = Form.useForm()
  useEffect(()=>{
    if(!registerModalOpen||currentPlatform!=='chatgpt')return
    let current=true
    apiFetch('/config').then(cfg=>{if(current)registerForm.setFieldsValue({mail_provider:cfg.mail_provider||'private_mailbox',mail_import_source:normalizeMailImportSource(cfg.mail_import_source,cfg.mail_provider),private_mailbox_domain:cfg.private_mailbox_domain||'',mailbox_pool_ids:[]})}).catch(()=>{})
    return()=>{current=false}
  },[registerModalOpen,currentPlatform,registerForm])
  const [addForm] = Form.useForm()
  const [detailForm] = Form.useForm()
  const { mode: chatgptRegistrationMode, setMode: setChatgptRegistrationMode } =
    usePersistentChatGPTRegistrationMode()
  const { registerFlow: chatgptRegisterFlow, setRegisterFlow: setChatgptRegisterFlow } =
    usePersistentChatGPTRegisterFlow()
  const { bind2fa: chatgptBind2fa, setBind2fa: setChatgptBind2fa } =
    usePersistentChatGPTBind2fa()
  const [importText, setImportText] = useState('')
  const [importLoading, setImportLoading] = useState(false)
  const [loginAfterImport, setLoginAfterImport] = useState(true)
  const [accountOperation, setAccountOperation] = useState<{
    kind: 'account_login' | 'rotate_2fa'
    body?: Record<string, unknown>
    taskId?: string
    count: number
  } | null>(null)
  const [accountOperationLoading, setAccountOperationLoading] = useState(false)
  const [taskId, setTaskId] = useState<string | null>(null)
  const [registerLoading, setRegisterLoading] = useState(false)
  const [cpaUploadLoading, setCpaUploadLoading] = useState<'all' | 'selected' | ''>('')
  const [statusSyncLoading, setStatusSyncLoading] = useState<
    'probe_selected' | 'probe_all' | 'remote_selected' | 'remote_all' | 'plus_selected' | 'plus_all' | 'team_selected' | 'team_all' | 'team_link_selected' | 'team_link_all' | 'extract_team_selected' | 'extract_team_all' | 'extract_team_redirect_selected' | 'extract_team_redirect_all' | 'join_team_invite_selected' | 'join_team_invite_all' | ''
  >('')
  const [batchTeamInviteOpen, setBatchTeamInviteOpen] = useState(false)
  const [batchTeamInviteScope, setBatchTeamInviteScope] = useState<'selected' | 'all'>('all')
  const [batchTeamInviteLink, setBatchTeamInviteLink] = useState('')
  const [batchTeamInviteRequestSeat, setBatchTeamInviteRequestSeat] = useState(false)
  const [backfillRtModalOpen, setBackfillRtModalOpen] = useState(false)
  const [backfillRtLoading, setBackfillRtLoading] = useState(false)
  const [backfillRtTaskId, setBackfillRtTaskId] = useState<string | null>(null)
  const [backfillRtForm] = Form.useForm()

  useEffect(() => {
    if (platform) setCurrentPlatform(platform)
  }, [platform])

  useEffect(() => {
    if (!detailModalOpen || !currentAccount) return
    detailForm.setFieldsValue({
      status: currentAccount.status,
      token: currentAccount.token,
    })
  }, [detailModalOpen, currentAccount, detailForm])

  const load = useCallback(async () => {
    if (createdAtStart && createdAtEnd && new Date(createdAtStart).getTime() > new Date(createdAtEnd).getTime()) {
      message.warning('开始时间不能晚于结束时间')
      setAccounts([])
      setTotal(0)
      return
    }

    setLoading(true)
    try {
      const params = new URLSearchParams({ platform: currentPlatform, page: String(page), page_size: String(pageSize) })
      if (search) params.set('email', search)
      if (filterStatus) params.set('status', filterStatus)
      if (filterPlusStatus) params.set('plus_status', filterPlusStatus)
      if (filterTeamStatus) params.set('team_status', filterTeamStatus)
      if (createdAtStart) params.set('created_at_start', createdAtStart)
      if (createdAtEnd) params.set('created_at_end', createdAtEnd)
      const data = await apiFetch(`/accounts?${params}`)
      setAccounts((data.items || []).map(normalizeAccount))
      setTotal(data.total)
    } finally {
      setLoading(false)
    }
  }, [currentPlatform, search, filterStatus, filterPlusStatus, filterTeamStatus, createdAtStart, createdAtEnd, page, pageSize])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if(!accounts.some(a=>a.extra?.last_inspection?.state==='pending'))return
    const timer=window.setInterval(()=>void load().catch(()=>{}),5000)
    return()=>window.clearInterval(timer)
  },[accounts,load])

  useEffect(() => {
    apiFetch(`/actions/${currentPlatform}`)
      .then((data) => setPlatformActions(data.actions || []))
      .catch(() => setPlatformActions([]))
  }, [currentPlatform])

  const copyText = (text: string) => {
    navigator.clipboard.writeText(text)
    message.success('已复制')
  }

  const copySecret = (label: string, text: string) => {
    if (!text) {
      message.warning(`该账号没有${label}`)
      return
    }
    navigator.clipboard.writeText(text)
    message.success(`${label}已复制`)
  }

  const getRefreshToken = (record: any): string => {
    try {
      const extra = JSON.parse(record.extra_json || '{}')
      return extra.refresh_token || extra.refreshToken || ''
    } catch {
      return ''
    }
  }

  const handleDelete = async (id: number) => {
    await apiFetch(`/accounts/${id}`, { method: 'DELETE' })
    message.success('删除成功')
    load()
  }

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) return
    await apiFetch('/accounts/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ ids: Array.from(selectedRowKeys) }),
    })
    message.success('批量删除成功')
    setSelectedRowKeys([])
    load()
  }

  const handleAdd = async () => {
    const values = await addForm.validateFields()
    await apiFetch('/accounts', {
      method: 'POST',
      body: JSON.stringify({ ...values, platform: currentPlatform }),
    })
    message.success('添加成功')
    setAddModalOpen(false)
    addForm.resetFields()
    load()
  }

  const handleImport = async () => {
    if (!importText.trim()) return
    setImportLoading(true)
    try {
      const lines = importText.trim().split('\n').filter(Boolean)
      const res = await apiFetch('/accounts/import', {
        method: 'POST',
        body: JSON.stringify({ platform: currentPlatform, lines, login_after_import: currentPlatform === 'chatgpt' && loginAfterImport }),
      })
      const summaryParts = [`新增 ${res.created || 0} 个`]
      if (res.updated) summaryParts.push(`更新 ${res.updated} 个`)
      if (res.skipped) summaryParts.push(`跳过重复 ${res.skipped} 个`)
      if (res.invalid) summaryParts.push(`格式无效 ${res.invalid} 行`)
      message.success(`导入完成：${summaryParts.join('，')}`)
      setImportModalOpen(false)
      setImportText('')
      if (res.task_id) setAccountOperation({ kind: 'account_login', taskId: res.task_id, count: res.total })
      load()
    } catch (e: any) {
      message.error(`导入失败: ${e.message}`)
    } finally {
      setImportLoading(false)
    }
  }

  const handleRegister = async () => {
    const values = await registerForm.validateFields()
    setRegisterLoading(true)
    try {
      const cfg = await apiFetch('/config')
      const executorType = normalizeExecutorForPlatform(currentPlatform, cfg.default_executor)
      const registerExtra = {
        mail_provider:resolveEffectiveMailProvider(values.mail_provider||cfg.mail_provider||'luckmail',values.mail_import_source||cfg.mail_import_source),
        mail_import_source:normalizeMailImportSource(values.mail_import_source||cfg.mail_import_source,values.mail_provider||cfg.mail_provider),
        mailbox_pool_ids:chatgptRegisterFlow==='phone'?[]:values.mailbox_pool_ids||[],
        applemail_base_url: cfg.applemail_base_url,
        applemail_pool_dir: cfg.applemail_pool_dir,
        applemail_pool_file: cfg.applemail_pool_file,
        applemail_mailboxes: cfg.applemail_mailboxes,
        laoudo_auth: cfg.laoudo_auth,
        laoudo_email: cfg.laoudo_email,
        laoudo_account_id: cfg.laoudo_account_id,
        gptmail_base_url: cfg.gptmail_base_url,
        gptmail_api_key: cfg.gptmail_api_key,
        gptmail_domain: cfg.gptmail_domain,
        maliapi_base_url: cfg.maliapi_base_url,
        maliapi_api_key: cfg.maliapi_api_key,
        maliapi_domain: cfg.maliapi_domain,
        maliapi_auto_domain_strategy: cfg.maliapi_auto_domain_strategy,
        yescaptcha_key: cfg.yescaptcha_key,
        moemail_api_url: cfg.moemail_api_url,
        moemail_api_key: cfg.moemail_api_key,
        skymail_api_base: cfg.skymail_api_base,
        skymail_token: cfg.skymail_token,
        skymail_domain: cfg.skymail_domain,
        cloudmail_api_base: cfg.cloudmail_api_base,
        cloudmail_admin_email: cfg.cloudmail_admin_email,
        cloudmail_admin_password: cfg.cloudmail_admin_password,
        cloudmail_domain: cfg.cloudmail_domain,
        cloudmail_subdomain: cfg.cloudmail_subdomain,
        cloudmail_timeout: cfg.cloudmail_timeout,
        duckmail_address: cfg.duckmail_address,
        duckmail_password: cfg.duckmail_password,
        duckmail_api_url: cfg.duckmail_api_url,
        duckmail_provider_url: cfg.duckmail_provider_url,
        duckmail_bearer: cfg.duckmail_bearer,
        freemail_api_url: cfg.freemail_api_url,
        freemail_admin_token: cfg.freemail_admin_token,
        freemail_username: cfg.freemail_username,
        freemail_password: cfg.freemail_password,
        freemail_domain: cfg.freemail_domain,
        cfworker_api_url: cfg.cfworker_api_url,
        private_mailbox_api_url: cfg.private_mailbox_api_url,
        private_mailbox_api_token: cfg.private_mailbox_api_token,
        private_mailbox_domain: cfg.private_mailbox_domain,
        cfworker_admin_token: cfg.cfworker_admin_token,
        cfworker_custom_auth: cfg.cfworker_custom_auth,
        cfworker_domain: cfg.cfworker_domain,
        cfworker_subdomain: cfg.cfworker_subdomain,
        cfworker_random_subdomain: parseBooleanConfigValue(cfg.cfworker_random_subdomain),
        cfworker_random_name_subdomain: parseBooleanConfigValue(cfg.cfworker_random_name_subdomain),
        cfworker_fingerprint: cfg.cfworker_fingerprint,
        luckmail_base_url: cfg.luckmail_base_url,
        luckmail_api_key: cfg.luckmail_api_key,
        luckmail_email_type: cfg.luckmail_email_type,
        luckmail_domain: cfg.luckmail_domain,
      }
      const chatgptRegistrationRequestAdapter =
        buildChatGPTRegistrationRequestAdapter(
          currentPlatform,
          chatgptRegistrationMode,
          chatgptRegisterFlow,
          chatgptBind2fa,
        )
      const adaptedRegisterExtra = chatgptRegistrationRequestAdapter
        ? chatgptRegistrationRequestAdapter.extendExtra(registerExtra)
        : registerExtra

      const res = await apiFetch('/tasks/register', {
        method: 'POST',
        body: JSON.stringify({
          platform: currentPlatform,
          count: values.count,
          concurrency: values.concurrency,
          register_retry_times: normalizeRegisterRetryTimes(values.register_retry_times),
          register_delay_seconds: values.register_delay_seconds || 0,
          executor_type: executorType,
          captcha_solver: cfg.default_captcha_solver || 'yescaptcha',
          proxy: null,
          extra: adaptedRegisterExtra,
          auto_extract_link: currentPlatform === 'chatgpt' && Boolean(values.auto_extract_link),
          team_invite_link: currentPlatform === 'chatgpt' ? (String(values.team_invite_link || '').trim() || null) : null,
        }),
      })
      setTaskId(res.task_id)
    } catch (e: any) {
      message.error(e.message || '启动注册失败')
    } finally {
      setRegisterLoading(false)
    }
  }

  const handleDetailSave = async () => {
    const values = await detailForm.validateFields()
    await apiFetch(`/accounts/${currentAccount.id}`, {
      method: 'PATCH',
      body: JSON.stringify(values),
    })
    message.success('保存成功')
    setDetailModalOpen(false)
    load()
  }

  const showBatchActionResult = (title: string, result: any) => {
    const lines = (result.items || [])
      .filter((item: any) => !item.ok)
      .map((item: any) => `[${item.id || '-'}] ${item.email || '-'}: ${item.message || '失败'}`)

    if (lines.length === 0) return

    Modal.info({
      title,
      width: 760,
      content: (
        <pre
          style={{
            margin: 0,
            maxHeight: 360,
            overflow: 'auto',
            padding: 12,
            borderRadius: 8,
            background: 'var(--bg-subtle)',
            fontSize: 12,
            lineHeight: 1.5,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {lines.join('\n')}
        </pre>
      ),
    })
  }

  const handleBatchStatusSync = async (
    kind: 'probe' | 'remote' | 'plus' | 'team' | 'team_link' | 'extract_team' | 'extract_team_redirect' | 'join_team_invite',
    scope: 'selected' | 'all',
    extraParams?: Record<string, unknown>,
  ) => {
    if (currentPlatform !== 'chatgpt') return

    const loadingKey = `${kind}_${scope}` as typeof statusSyncLoading
    const actionMap = {
      probe: { id: 'probe_local_status', label: '本地状态同步' },
      plus: { id: 'check_plus_trial', label: 'Plus 试用检测' },
      team: { id: 'check_team_trial', label: 'Team 免费检测' },
      team_link: { id: 'check_team_trial_and_link', label: 'Team 免费检测并提链' },
      extract_team: { id: 'extract_team_link', label: 'Team 免费长链提取' },
      extract_team_redirect: { id: 'extract_team_redirect_link', label: 'Team 长链(redirect)提取' },
      join_team_invite: { id: 'join_team_invite', label: '加入 Team 空间' },
      remote: { id: 'sync_cliproxyapi_status', label: 'CLIProxyAPI 状态同步' },
    } as const
    const actionId = actionMap[kind].id
    const actionLabel = actionMap[kind].label
    const scopeLabel = scope === 'selected' ? '所选账号' : '当前筛选账号'
    const toastKey = `status-sync:${loadingKey}`

    const body: Record<string, unknown> = {
      params: extraParams || {},
    }

    if (scope === 'selected') {
      const accountIds = Array.from(selectedRowKeys)
        .map((value) => Number(value))
        .filter((value) => Number.isInteger(value) && value > 0)

      if (accountIds.length === 0) {
        message.warning('请先选择要同步的账号')
        return
      }
      body.account_ids = accountIds
    } else {
      body.all_filtered = true
      if (search) body.email = search
      if (filterStatus) body.status = filterStatus
      if (filterPlusStatus) body.plus_status = filterPlusStatus
      if (filterTeamStatus) body.team_status = filterTeamStatus
    }

    setStatusSyncLoading(loadingKey)
    message.loading({ content: `${scopeLabel}${actionLabel}进行中...`, key: toastKey, duration: 0 })
    try {
      const result = await apiFetch(`/actions/${currentPlatform}/${actionId}/batch`, {
        method: 'POST',
        body: JSON.stringify(body),
      })

      if (!result.total) {
        message.info({ content: '没有可处理的账号', key: toastKey })
      } else if (!result.failed) {
        message.success({ content: `${scopeLabel}${actionLabel}完成：成功 ${result.success} / ${result.total}`, key: toastKey })
      } else if (!result.success) {
        message.error({ content: `${scopeLabel}${actionLabel}失败：成功 ${result.success} / ${result.total}`, key: toastKey })
      } else {
        message.warning({ content: `${scopeLabel}${actionLabel}部分完成：成功 ${result.success} / ${result.total}`, key: toastKey })
      }

      showBatchActionResult(`${scopeLabel}${actionLabel}结果`, result)
      await load()
    } catch (e: any) {
      message.error({ content: `${actionLabel}失败: ${e.message}`, key: toastKey })
    } finally {
      setStatusSyncLoading('')
    }
  }

  const handleBatchUploadCpa = async (scope: 'selected' | 'all') => {
    const toastKey = `batch-upload-cpa:${scope}`
    const scopeLabel = scope === 'selected' ? '所选账号' : '当前筛选账号'

    const body: Record<string, unknown> = {
      params: {},
    }

    if (scope === 'selected') {
      const accountIds = Array.from(selectedRowKeys)
        .map((value) => Number(value))
        .filter((value) => Number.isInteger(value) && value > 0)

      if (accountIds.length === 0) {
        message.warning('请先选择要导入 CPA 的账号')
        return
      }
      body.account_ids = accountIds
    } else {
      body.all_filtered = true
      if (search) body.email = search
      if (filterStatus) body.status = filterStatus
      if (filterPlusStatus) body.plus_status = filterPlusStatus
      if (filterTeamStatus) body.team_status = filterTeamStatus
    }

    setCpaUploadLoading(scope)
    message.loading({ content: `${scopeLabel}导入 CPA 进行中...`, key: toastKey, duration: 0 })
    try {
      const result = await apiFetch(`/actions/${currentPlatform}/upload_cpa/batch`, {
        method: 'POST',
        body: JSON.stringify(body),
      })

      if (!result.total) {
        message.info({ content: '没有可处理的账号', key: toastKey })
      } else if (!result.failed) {
        message.success({ content: `${scopeLabel}导入 CPA 完成：成功 ${result.success} / ${result.total}`, key: toastKey })
      } else if (!result.success) {
        message.error({ content: `${scopeLabel}导入 CPA 失败：成功 ${result.success} / ${result.total}`, key: toastKey })
      } else {
        message.warning({ content: `${scopeLabel}导入 CPA 部分完成：成功 ${result.success} / ${result.total}`, key: toastKey })
      }

      showBatchActionResult(`${scopeLabel}导入 CPA 结果`, result)
      await load()
    } catch (e: any) {
      message.error({ content: `导入 CPA 失败: ${e.message}`, key: toastKey })
    } finally {
      setCpaUploadLoading('')
    }
  }

  const missingRtCount = accounts.filter((item) => !getRefreshToken(item)).length

  const handleBackfillRt = async () => {
    const values = await backfillRtForm.validateFields()
    const scope = selectedRowKeys.length > 0 ? 'selected' : 'all'

    const body: Record<string, unknown> = {
      only_missing_rt: values.only_missing_rt !== false,
      allow_login: values.allow_login !== false,
      concurrency: Number(values.concurrency) || 1,
      delay_seconds: Number(values.delay_seconds) || 0,
    }

    if (scope === 'selected') {
      body.account_ids = Array.from(selectedRowKeys)
        .map((value) => Number(value))
        .filter((value) => Number.isInteger(value) && value > 0)
    } else {
      body.all_filtered = true
      if (search) body.email = search
      if (filterStatus) body.status = filterStatus
      if (filterPlusStatus) body.plus_status = filterPlusStatus
      if (filterTeamStatus) body.team_status = filterTeamStatus
    }

    setBackfillRtLoading(true)
    try {
      const result = await apiFetch('/tasks/backfill-rt', {
        method: 'POST',
        body: JSON.stringify(body),
      })
      setBackfillRtTaskId(result.task_id)
      message.success(`已开始给 ${result.total} 个账号补 RT`)
    } catch (e) {
      message.error(`补 RT 启动失败: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBackfillRtLoading(false)
    }
  }

  const closeBackfillRtModal = () => {
    setBackfillRtModalOpen(false)
    setBackfillRtTaskId(null)
    backfillRtForm.resetFields()
  }

  const getStatusSyncScope = (): 'selected' | 'all' => (selectedRowKeys.length > 0 ? 'selected' : 'all')

  const getUploadCpaScope = (): 'selected' | 'all' => (selectedRowKeys.length > 0 ? 'selected' : 'all')

  const uploadCpaButtonLabel = () => {
    const scope = getUploadCpaScope()
    const count = scope === 'selected' ? selectedRowKeys.length : total
    return scope === 'selected' ? `导入所选 CPA (${count})` : `导入筛选 CPA (${count})`
  }

  const isChatgptPlatform = currentPlatform === 'chatgpt'
  const hasUploadCpaAction = platformActions.some((item) => item?.id === 'upload_cpa')
  const monospaceStyle: React.CSSProperties = {
    fontFamily: 'SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace',
    fontSize: 12,
  }
  const secondaryTextStyle: React.CSSProperties = {
    fontSize: 12,
    color: token.colorTextSecondary,
  }
  const cellStackStyle: React.CSSProperties = {
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    minWidth: 0,
  }
  // 复制按钮紧跟在截断后的密文右边，别被超长 token 顶到列的最右侧。
  const secretCellStyle: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    gap: 6,
    minWidth: 0,
  }
  const secretPreviewStyle: React.CSSProperties = {
    ...monospaceStyle,
    flex: 1,
    minWidth: 0,
    filter: 'blur(4px)',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    opacity: 0.9,
  }
  const columns: any[] = [
    {
      title: '邮箱',
      dataIndex: 'email',
      key: 'email',
      width: 330,
      render: (text: string, record: any) => (
        <div style={cellStackStyle}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <Text
              style={{ ...monospaceStyle, flex: 1, minWidth: 0, whiteSpace: 'nowrap' }}
              ellipsis={{ tooltip: text }}
            >
              {text}
            </Text>
            <Button type="text" size="small" icon={<CopyOutlined />} onClick={() => copyText(text)} />
          </div>
          <Text type="secondary" style={secondaryTextStyle} ellipsis={{ tooltip: record.user_id || `账号 #${record.id}` }}>
            {record.user_id ? `UID: ${record.user_id}` : `账号 #${record.id}`}
          </Text>
          {isChatgptPlatform && <AccountQuickTools account={record} onMailbox={()=>openMailbox(record.id)} onRefresh={load} />}
        </div>
      ),
    },
    {
      title: '密码',
      dataIndex: 'password',
      key: 'password',
      width: 150,
      render: (text: string) => (
        <div style={cellStackStyle}>
          {isChatgptPlatform&&<Tag style={{alignSelf:'flex-start'}} color={text?'green':'default'}>{text?'已保存':'未保存'}</Tag>}
          <div style={secretCellStyle}>
          <Text style={secretPreviewStyle} title={text}>
            {text}
          </Text>
          <Button type="text" size="small" aria-label="复制密码" disabled={!text} icon={<CopyOutlined />} onClick={() => copyText(text)} />
          </div>
        </div>
      ),
    },
    {
      title: 'RT',
      key: 'refresh_token',
      width: 150,
      render: (_: any, record: any) => {
        const rt = getRefreshToken(record)
        if (!rt) return <span style={{ color: 'var(--text-muted)' }}>-</span>
        return (
          <div style={secretCellStyle}>
            <Text style={{ ...secretPreviewStyle, fontSize: 11 }} title={rt}>
              {rt}
            </Text>
            <Button type="text" size="small" icon={<CopyOutlined />} onClick={() => copyText(rt)} />
          </div>
        )
      },
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      render: (status: string) => <Tag color={STATUS_COLORS[status] || 'default'}>{status}</Tag>,
    },
  ]

  if (isChatgptPlatform) {
    columns.splice(0,columns.length,
      {title:'账号 / 邮箱',key:'identity',width:405,render:(_:unknown,record:any)=><AccountIdentityCell account={record} onMailbox={()=>openMailbox(record.id)} onRefresh={load}/>},
      {title:'注册方式',key:'registration',width:95,render:(_:unknown,record:any)=><AccountRegistrationCell account={record}/>},
      {title:'出口国家 / IP',key:'account_network',width:140,render:(_:unknown,record:any)=><AccountNetworkCell account={record}/>},
      {title:'凭据 / 查活',key:'credentials',width:120,render:(_:unknown,record:any)=><AccountCredentialsCell account={record} onRefresh={load}/>},
      {title:'套餐 / 试用优惠',key:'subscription',width:205,render:(_:unknown,record:any)=><AccountSubscriptionCell account={record}/>},
      {title:'试用 / 支付链接',key:'payment',width:150,render:(_:unknown,record:any)=><AccountPaymentCell account={record}/>},
      {title:'密码',key:'password_state',width:80,render:(_:unknown,record:any)=><Tooltip title={record.password?'已保存密码，点击复制':'本系统未保存密码'}><Tag color={record.password?'cyan':'default'} style={{cursor:record.password?'pointer':'default'}} onClick={()=>{if(record.password)void copyText(record.password)}}>{record.password?'已保存':'未保存'}</Tag></Tooltip>},
      {
        title: '2FA', key: 'two_factor', width: 150,
        render: (_: unknown, record: any) => (
          <Space wrap size={4}>
            <Tooltip title={record.totpSecret ? '点击复制已保存的 2FA 密钥' : '未保存 2FA 密钥'}>
              <Tag color={record.totpSecret ? 'cyan' : 'default'} style={{ cursor: record.totpSecret ? 'pointer' : 'default', marginInlineEnd: 0 }}
                onClick={() => { if (record.totpSecret) void copySecret('2FA 密钥', record.totpSecret) }}>
                {record.totpSecret ? '密钥已保存' : '未记录'}
              </Tag>
            </Tooltip>
          </Space>
        ),
      },
    )
  } else {
    if (hasUploadCpaAction) {
      columns.push({
        title: 'CPA',
        key: 'cpa_sync',
        width: 120,
        render: (_: any, record: any) => {
          const cpaMeta = uploadSyncMeta(record.cpaSync || {})
          return (
            <Tag color={cpaMeta.color} title={uploadSyncTitle('CPA', record.cpaSync || {})}>
              {cpaMeta.label}
            </Tag>
          )
        },
      })
    }

    columns.push(
      {
        title: '地区',
        dataIndex: 'region',
        key: 'region',
        width: 100,
        render: (text: string) => text || '-',
      },
      {
        title: '试用链接',
        dataIndex: 'cashier_url',
        key: 'cashier_url',
        width: 120,
        render: (url: string) =>
          url ? (
            <Space size={0}>
              <Button type="text" size="small" icon={<CopyOutlined />} onClick={() => copyText(url)} />
              <Button type="text" size="small" icon={<LinkOutlined />} onClick={() => window.open(url, '_blank')} />
            </Space>
          ) : (
            '-'
          ),
      },
    )
  }

  columns.push(
    {
      title: '注册时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: isChatgptPlatform ? 105 : 132,
      render: (text: string) => {
        const formatted = formatCreatedAt(text)
        return (
          <div style={cellStackStyle}>
            <Text style={{ fontSize: 13 }}>{formatted.date}</Text>
            {formatted.time ? <Text type="secondary" style={secondaryTextStyle}>{formatted.time}</Text> : null}
          </div>
        )
      },
    },
    {
      title: '操作',
      key: 'action',
      width: isChatgptPlatform ? 110 : 150,
      fixed: isChatgptPlatform ? 'right' : undefined,
      render: (_: any, record: any) => (
        <Space size={4} wrap>
          <Button type="link" size="small" onClick={() => { setCurrentAccount(record); setDetailModalOpen(true); }}>
            详情
          </Button>
          <Popconfirm
            title="确认删除该账号吗？"
            onConfirm={() => handleDelete(record.id)}
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
          >
            <Button type="link" size="small" danger>
              删除
            </Button>
          </Popconfirm>
          <ActionMenu
            acc={record}
            onRefresh={load}
            actions={platformActions}
            onPushCockpitTools={(account) =>
              setCockpitPushTarget({
                mode: 'single',
                count: 1,
                label: account.email,
                accountIds: [Number(account.id)],
                autoTrigger: true,
              })
            }
          />
        </Space>
      ),
    },
  )

  const statusSyncMenuItems: MenuProps['items'] = [
    {
      key: `probe:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `同步所选本地状态 (${selectedRowKeys.length})`
          : `同步当前筛选本地状态 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `plus:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `检测所选 Plus 试用资格 (${selectedRowKeys.length})`
          : `检测当前筛选 Plus 试用资格 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `team:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `检测所选 Team 免费资格 (${selectedRowKeys.length})`
          : `检测当前筛选 Team 免费资格 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `team_link:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `检测所选 Team 免费并提链 (${selectedRowKeys.length})`
          : `检测当前筛选 Team 免费并提链 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `extract_team:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `提取所选 Team 免费长链 (${selectedRowKeys.length})`
          : `提取当前筛选 Team 免费长链 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `extract_team_redirect:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `提取所选 Team 长链(redirect) (${selectedRowKeys.length})`
          : `提取当前筛选 Team 长链(redirect) (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `join_team_invite:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `将所选账号加入 Team 空间 (${selectedRowKeys.length})`
          : `将当前筛选账号加入 Team 空间 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
    {
      key: `remote:${getStatusSyncScope()}`,
      label:
        getStatusSyncScope() === 'selected'
          ? `同步所选 CLIProxyAPI 状态 (${selectedRowKeys.length})`
          : `同步当前筛选 CLIProxyAPI 状态 (${total})`,
      disabled: getStatusSyncScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0,
    },
  ]

  return (
    <div className="accounts-page">
      <AccountMailboxDrawer id={mailboxId} onClose={closeMailbox} />
      <PageHeader eyebrow="ACCOUNT LIBRARY" title={currentPlatform ? `${getPlatformLabel(currentPlatform)} 账号` : '全部账号'} description="集中管理账号资料、订阅状态与访问凭据。" />
      <div className="account-toolbar">
        <Space wrap className="account-filters">
          <Input.Search
            placeholder="搜索邮箱..."
            allowClear
            onSearch={(v) => { setPage(1); setSearch(v) }}
            style={{ width: 200 }}
          />
          <Select
            placeholder="状态筛选"
            allowClear
            style={{ width: 120 }}
            onChange={(v) => { setPage(1); setFilterStatus(v) }}
            options={[
              { value: 'registered', label: '已注册' },
              { value: 'trial', label: '试用中' },
              { value: 'subscribed', label: '已订阅' },
              { value: 'expired', label: '已过期' },
              { value: 'invalid', label: '已失效' },
            ]}
          />
          {currentPlatform === 'chatgpt' && (
            <>
              <Select
                placeholder="Plus 试用"
                allowClear
                style={{ width: 150 }}
                onChange={(v) => { setPage(1); setFilterPlusStatus(v || '') }}
                options={PLUS_TRIAL_FILTERS}
              />
              <Select
                placeholder="Team 免费"
                allowClear
                style={{ width: 150 }}
                onChange={(v) => { setPage(1); setFilterTeamStatus(v || '') }}
                options={TEAM_TRIAL_FILTERS}
              />
            </>
          )}
          <DatePicker
            showTime
            allowClear
            placeholder="开始时间"
            onChange={(value) => { setPage(1); setCreatedAtStart(value ? value.toISOString() : '') }}
          />
          <DatePicker
            showTime
            allowClear
            placeholder="结束时间"
            onChange={(value) => { setPage(1); setCreatedAtEnd(value ? value.toISOString() : '') }}
          />
          <Text type="secondary">{total} 个账号</Text>
          {selectedRowKeys.length > 0 && (
            <Text type="success">已选 {selectedRowKeys.length} 个</Text>
          )}
        </Space>
        <Space wrap className="account-actions">
          {currentPlatform === 'chatgpt' && (
            <Dropdown
              trigger={['click']}
              menu={{
                items: statusSyncMenuItems,
                onClick: ({ key }) => {
                  const [kind, scope] = String(key).split(':') as [
                    'probe' | 'remote' | 'plus' | 'team' | 'team_link' | 'extract_team' | 'extract_team_redirect' | 'join_team_invite',
                    'selected' | 'all',
                  ]
                  if (kind === 'join_team_invite') {
                    try {
                      const saved = localStorage.getItem('chatgpt_team_invite_link') || ''
                      if (!batchTeamInviteLink && saved) setBatchTeamInviteLink(saved)
                    } catch { /* ignore */ }
                    setBatchTeamInviteScope(scope)
                    setBatchTeamInviteOpen(true)
                    return
                  }
                  handleBatchStatusSync(kind, scope)
                },
              }}
            >
              <Button
                icon={<SyncOutlined />}
                loading={statusSyncLoading !== ''}
                disabled={total === 0}
              >
                状态同步
              </Button>
            </Dropdown>
          )}
          {currentPlatform === 'chatgpt' && (
            <Button
              icon={<KeyOutlined />}
              onClick={() => setBackfillRtModalOpen(true)}
              disabled={total === 0}
            >
              {selectedRowKeys.length > 0 ? `补 RT (${selectedRowKeys.length})` : '补 RT'}
            </Button>
          )}
          {currentPlatform !== 'chatgpt' && hasUploadCpaAction && (
            <Popconfirm
              title={
                getUploadCpaScope() === 'selected'
                  ? `确认导入所选 ${selectedRowKeys.length} 个账号到 CPA？`
                  : `确认导入当前筛选范围内 ${total} 个账号到 CPA？`
              }
              onConfirm={() => handleBatchUploadCpa(getUploadCpaScope())}
              okText="确认"
              cancelText="取消"
            >
              <Button
                loading={cpaUploadLoading === 'selected' || cpaUploadLoading === 'all'}
                icon={<UploadOutlined />}
                disabled={getUploadCpaScope() === 'selected' ? selectedRowKeys.length === 0 : total === 0}
              >
                {uploadCpaButtonLabel()}
              </Button>
            </Popconfirm>
          )}
          {selectedRowKeys.length > 0 && (
            <Popconfirm
              title={`确认删除选中的 ${selectedRowKeys.length} 个账号？`}
              onConfirm={handleBatchDelete}
              okText="删除"
              cancelText="取消"
              okButtonProps={{ danger: true }}
            >
              <Button danger icon={<DeleteOutlined />}>删除 {selectedRowKeys.length} 个</Button>
            </Popconfirm>
          )}
          {currentPlatform === 'chatgpt' && (['account_login', 'rotate_2fa'] as const).map(kind => (
            <Button key={kind} disabled={!total} onClick={() => setAccountOperation({
              kind,
              count: selectedRowKeys.length || total,
              body: selectedRowKeys.length
                ? { account_ids: selectedRowKeys.map(Number) }
                : { all_filtered: true, email: search, status: filterStatus, plus_status: filterPlusStatus, team_status: filterTeamStatus,
                    created_at_start: createdAtStart || undefined, created_at_end: createdAtEnd || undefined },
            })}>
              {kind === 'account_login' ? '批量登录' : '批量更换 2FA'}
            </Button>
          ))}
          {currentPlatform === 'chatgpt' && (
            <Button
              icon={<SendOutlined />}
              disabled={total === 0}
              onClick={() =>
                setCockpitPushTarget(
                  selectedRowKeys.length > 0
                    ? {
                        mode: selectedRowKeys.length === 1 ? 'single' : 'batch',
                        count: selectedRowKeys.length,
                        label:
                          selectedRowKeys.length === 1
                            ? accounts.find((a) => String(a.id) === String(selectedRowKeys[0]))?.email
                            : undefined,
                        accountIds: selectedRowKeys.map(Number),
                        autoTrigger: false,
                      }
                    : {
                        mode: 'batch',
                        count: total,
                        filters: {
                          all_filtered: true,
                          email: search,
                          status: filterStatus,
                          plus_status: filterPlusStatus,
                          team_status: filterTeamStatus,
                          created_at_start: createdAtStart || undefined,
                          created_at_end: createdAtEnd || undefined,
                        },
                        autoTrigger: false,
                      },
                )
              }
            >
              {selectedRowKeys.length > 0
                ? `推送 Cockpit Tools (${selectedRowKeys.length})`
                : '推送 Cockpit Tools'}
            </Button>
          )}
          <Button icon={<UploadOutlined />} onClick={() => setImportModalOpen(true)}>导入</Button>
          <Button
            icon={<DownloadOutlined />}
            onClick={() => setExportModalOpen(true)}
            disabled={total === 0}
          >
            {selectedRowKeys.length > 0 ? `导出 (${selectedRowKeys.length})` : '导出'}
          </Button>
          <Button icon={<PlusOutlined />} onClick={() => setAddModalOpen(true)}>新增</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setRegisterModalOpen(true)}>注册</Button>
          <Button aria-label="刷新账号" icon={<ReloadOutlined spin={loading} />} onClick={load} />
        </Space>
      </div>

      <Table
        rowKey="id"
        columns={columns}
        dataSource={accounts}
        loading={loading}
        size="middle"
        rowSelection={{
          selectedRowKeys,
          onChange: setSelectedRowKeys,
        }}
        pagination={{ total, current: page, pageSize, showSizeChanger: true, pageSizeOptions: ['20', '50', '100'], onChange: (p, ps) => { setPage(p); setPageSize(ps) } }}
        scroll={{ x: isChatgptPlatform ? 1540 : 980 }}
        className={isChatgptPlatform ? "account-reference-table" : undefined}
        onRow={(record) => ({
          onDoubleClick: () => {
            setCurrentAccount(record)
            setDetailModalOpen(true)
          },
        })}
      />

      <Modal
        title={`注册 ${currentPlatform}`}
        open={registerModalOpen}
        onCancel={() => { setRegisterModalOpen(false); setTaskId(null); registerForm.resetFields(); }}
        footer={null}
        width={500}
        maskClosable={false}
      >
        {!taskId ? (
          <Form form={registerForm} layout="vertical" onFinish={handleRegister}>
            {currentPlatform==='chatgpt'&&<><Form.Item name="mail_provider" hidden><Input/></Form.Item><Form.Item name="mail_import_source" hidden><Input/></Form.Item></>}
            <Form.Item name="count" label="注册数量" initialValue={1} rules={[{ required: true }]}>
              <Input type="number" min={1} />
            </Form.Item>
            <Form.Item name="concurrency" label="并发数" initialValue={1} rules={[{ required: true }]}>
              <Input type="number" min={1} />
            </Form.Item>
            <Form.Item name="register_delay_seconds" label="每个注册延迟(秒)" initialValue={0}>
              <InputNumber min={0} precision={1} step={0.5} style={{ width: '100%' }} placeholder="0 = 不延迟" />
            </Form.Item>
            <Form.Item
              name="register_retry_times"
              label="失败重试轮数"
              initialValue={DEFAULT_REGISTER_RETRY_TIMES}
              tooltip="整条注册流程失败后自动重开一轮：换新邮箱 / 新号码 / 新会话。0 表示失败即止。手机注册连续两轮都「建出了号却一条短信都没收到」时会提前收手，不再多造孤号。"
            >
              <InputNumber min={0} max={10} precision={0} style={{ width: '100%' }} placeholder="1" />
            </Form.Item>
            {currentPlatform === 'chatgpt' && (
              <>
                <RegistrationAutoLink />
                <Form.Item
                  name="team_invite_link"
                  label="注册后自动加入 Team 空间（可选）"
                  extra="填 Team 邀请链接（如 https://chatgpt.com/invite#AbCd-1234）或邀请码，注册完成后自动加入空间；加空间失败不会丢失账号。"
                >
                  <Input allowClear placeholder="https://chatgpt.com/invite#AbCd-1234（留空不加入）" />
                </Form.Item>
                <Form.Item label="注册方式">
                  <ChatGPTRegisterFlowSelect
                    flow={chatgptRegisterFlow}
                    onChange={setChatgptRegisterFlow}
                  />
                </Form.Item>
                {chatgptRegisterFlow!=='phone'&&<RegistrationMailboxSelect form={registerForm}/>}
                <Form.Item label="ChatGPT Token 方案">
                  <ChatGPTRegistrationModeSwitch
                    mode={chatgptRegistrationMode}
                    onChange={setChatgptRegistrationMode}
                  />
                </Form.Item>
                <Form.Item label="绑定 2FA">
                  <ChatGPTBind2faSwitch
                    enabled={chatgptBind2fa}
                    onChange={setChatgptBind2fa}
                  />
                </Form.Item>
              </>
            )}
            <Form.Item>
              <Button type="primary" htmlType="submit" block loading={registerLoading}>
                开始注册
              </Button>
            </Form.Item>
          </Form>
        ) : (
          <TaskLogPanel taskId={taskId} onDone={() => { load(); }} />
        )}
      </Modal>

      <Modal
        title="批量补 RT"
        open={backfillRtModalOpen}
        onCancel={closeBackfillRtModal}
        footer={null}
        width={backfillRtTaskId ? 720 : 520}
        maskClosable={false}
      >
        {!backfillRtTaskId ? (
          <>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message={
                selectedRowKeys.length > 0
                  ? `处理所选 ${selectedRowKeys.length} 个账号`
                  : `处理当前筛选的 ${total} 个账号（本页缺 RT ${missingRtCount} 个）`
              }
              description="先用库里的会话直接换 refresh_token；会话失效时再用邮箱密码重新登录，可能需要收一封验证码。"
            />
            <Form form={backfillRtForm} layout="vertical" onFinish={handleBackfillRt}>
              <Form.Item
                name="only_missing_rt"
                label="只补缺 RT 的账号"
                initialValue={true}
                valuePropName="checked"
                extra="关掉会给已有 RT 的账号也重新换一次，没必要时别开"
              >
                <Switch />
              </Form.Item>
              <Form.Item
                name="allow_login"
                label="会话失效时用邮箱密码重登"
                initialValue={true}
                valuePropName="checked"
                extra="关掉则只尝试复用会话，快但成功率低"
              >
                <Switch />
              </Form.Item>
              <Form.Item name="concurrency" label="并发数" initialValue={1}>
                <InputNumber min={1} max={10} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item
                name="delay_seconds"
                label="每个账号间隔(秒)"
                initialValue={5}
                extra="连续打授权链容易触发风控，建议留几秒"
              >
                <InputNumber min={0} precision={1} step={1} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item>
                <Button type="primary" htmlType="submit" block loading={backfillRtLoading}>
                  开始补 RT
                </Button>
              </Form.Item>
            </Form>
          </>
        ) : (
          <TaskLogPanel taskId={backfillRtTaskId} kind="backfill_rt" onDone={() => { load() }} />
        )}
      </Modal>

      <Modal
        title="手动新增账号"
        open={addModalOpen}
        onCancel={() => { setAddModalOpen(false); addForm.resetFields(); }}
        onOk={handleAdd}
        okText="确定"
        cancelText="取消"
        maskClosable={false}
      >
        <Form form={addForm} layout="vertical">
          <Form.Item name="email" label="邮箱" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item name="token" label="Token">
            <Input />
          </Form.Item>
          <Form.Item name="cashier_url" label="试用链接">
            <Input />
          </Form.Item>
          <Form.Item name="status" label="状态" initialValue="registered">
            <Select
              options={[
                { value: 'registered', label: '已注册' },
                { value: 'trial', label: '试用中' },
                { value: 'subscribed', label: '已订阅' },
              ]}
            />
          </Form.Item>
        </Form>
      </Modal>

      <AccountExportModal
        open={exportModalOpen}
        onClose={() => setExportModalOpen(false)}
        filters={{
          platform: currentPlatform,
          email: search,
          status: filterStatus,
          plus_status: filterPlusStatus,
          team_status: filterTeamStatus,
          created_at_start: createdAtStart,
          created_at_end: createdAtEnd,
        }}
        selectedIds={Array.from(selectedRowKeys)
          .map((value) => Number(value))
          .filter((value) => Number.isInteger(value) && value > 0)}
        filteredTotal={total}
      />

      <Modal open={!!accountOperation} title={accountOperation?.kind === 'rotate_2fa' ? '更换 2FA' : '登录获取凭证'}
        onCancel={() => { setAccountOperation(null); void load() }} footer={null} width={680} maskClosable={false}>
        {accountOperation?.taskId ? (
          <TaskLogPanel taskId={accountOperation.taskId} kind={accountOperation.kind} onDone={() => { void load() }} />
        ) : accountOperation && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Typography.Text>将按顺序处理 {accountOperation.count} 个账号。</Typography.Text>
            <Typography.Text type="secondary">
              {accountOperation.kind === 'rotate_2fa'
                ? '优先使用现有登录凭证更换官网验证器，必要时自动重新登录。新密钥保存后「2FA 验证码」自动更新。'
                : '使用账号密码和已保存的 2FA 登录，成功后保存访问凭证。'}
            </Typography.Text>
            <Button type="primary" loading={accountOperationLoading} onClick={async () => {
              setAccountOperationLoading(true)
              try {
                const result = await apiFetch(accountOperation.kind === 'rotate_2fa' ? '/tasks/rotate-2fa' : '/tasks/account-login', {
                  method: 'POST', body: JSON.stringify(accountOperation.body),
                })
                setAccountOperation(current => current ? { ...current, taskId: result.task_id } : null)
              } catch (error) {
                message.error(error instanceof Error ? error.message : '启动失败')
              } finally {
                setAccountOperationLoading(false)
              }
            }}>开始{accountOperation.kind === 'rotate_2fa' ? '更换' : '登录'}</Button>
          </Space>
        )}
      </Modal>

      <Modal
        title="批量导入"
        open={importModalOpen}
        onCancel={() => { setImportModalOpen(false); setImportText(''); }}
        onOk={handleImport}
        okText="确定"
        cancelText="取消"
        confirmLoading={importLoading}
        maskClosable={false}
      >
        <p style={{ marginBottom: 8, fontSize: 12, color: 'var(--text-muted)', lineHeight: 1.6 }}>
          支持卡密 <code style={{ background: 'var(--bg-subtle)', padding: '2px 4px', borderRadius: 4 }}>email----password----2FA密钥----free</code>（自动忽略 <code style={{ background: 'var(--bg-subtle)', padding: '2px 4px', borderRadius: 4 }}>----free</code>，自动识别 2FA / AT / RT / 链接），也兼容空格格式 <code style={{ background: 'var(--bg-subtle)', padding: '2px 4px', borderRadius: 4 }}>email password [cashier_url]</code>。
        </p>
        <Input.TextArea
          value={importText}
          onChange={(e) => setImportText(e.target.value)}
          rows={8}
          placeholder={'user@icloud.com----password----JBSWY3DPEHPK3PXP----free\nuser@example.com password'}
          style={{ fontFamily: 'monospace' }}
        />
        {currentPlatform === 'chatgpt' && <Space style={{ marginTop: 12 }}>
          <Switch checked={loginAfterImport} onChange={setLoginAfterImport} />
          <Typography.Text>导入后按顺序自动登录</Typography.Text>
        </Space>}
      </Modal>

      <Modal
        title="账号详情"
        open={detailModalOpen}
        onCancel={() => setDetailModalOpen(false)}
        onOk={handleDetailSave}
        okText="保存"
        cancelText="取消"
        maskClosable={false}
        width={760}
        styles={{ body: { maxHeight: '72vh', overflowY: 'auto' } }}
      >
        {currentAccount && (
          <>
            <Form form={detailForm} layout="vertical" initialValues={currentAccount}>
              <Form.Item name="status" label="状态">
                <Select
                  options={[
                    { value: 'registered', label: '已注册' },
                    { value: 'trial', label: '试用中' },
                    { value: 'subscribed', label: '已订阅' },
                    { value: 'expired', label: '已过期' },
                    { value: 'invalid', label: '已失效' },
                  ]}
                />
              </Form.Item>
              <Form.Item name="token" label="Access Token">
                <Input.TextArea rows={2} style={{ fontFamily: 'monospace' }} />
              </Form.Item>
            </Form>
            {(() => {
              const rt = getRefreshToken(currentAccount)
              if (!rt) return null
              return (
                <div style={{ marginTop: 8 }}>
                  <div style={{ marginBottom: 4, fontWeight: 500, fontSize: 13 }}>Refresh Token</div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 8,
                      background: token.colorFillAlter,
                      border: `1px solid ${token.colorBorder}`,
                      borderRadius: token.borderRadius,
                      padding: '8px 10px',
                    }}
                  >
                    <Text
                      style={{ fontFamily: 'monospace', fontSize: 11, wordBreak: 'break-all', flex: 1, userSelect: 'text' }}
                      copyable={{ text: rt, tooltips: ['复制 RT', '已复制'] }}
                    >
                      {rt}
                    </Text>
                  </div>
                </div>
              )
            })()}
            {currentAccount.totpSecret ? (
              <div style={{ marginTop: 8 }}>
                <div style={{ marginBottom: 4, fontWeight: 500, fontSize: 13 }}>TOTP 2FA 密钥</div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 8,
                    background: token.colorFillAlter,
                    border: `1px solid ${token.colorBorder}`,
                    borderRadius: token.borderRadius,
                    padding: '8px 10px',
                  }}
                >
                  <Text
                    style={{ fontFamily: 'monospace', fontSize: 12, wordBreak: 'break-all', flex: 1, userSelect: 'text' }}
                    copyable={{ text: currentAccount.totpSecret, tooltips: ['复制密钥', '已复制'] }}
                  >
                    {currentAccount.totpSecret}
                  </Text>
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  在验证器 App 里选「手动输入密钥」，账户名填 {currentAccount.email}。
                </Text>
              </div>
            ) : null}
            {currentPlatform === 'chatgpt' ? (
              <DetailSection title="本地真实状态">
                {currentAccount.chatgptLocal && Object.keys(currentAccount.chatgptLocal).length > 0 ? (
                  <LocalProbeSummary probe={currentAccount.chatgptLocal} />
                ) : (
                  <Text type="secondary">尚未探测。可在操作菜单中点击“探测本地状态”。</Text>
                )}
              </DetailSection>
            ) : null}
            {currentPlatform === 'chatgpt' ? (
              <DetailSection title="CLIProxyAPI 状态">
                {currentAccount.cliproxySync && Object.keys(currentAccount.cliproxySync).length > 0 ? (
                  <CliproxySyncSummary sync={currentAccount.cliproxySync} />
                ) : (
                  <Text type="secondary">尚未同步。可在操作菜单中点击“同步 CLIProxyAPI 状态”。</Text>
                )}
              </DetailSection>
            ) : null}
          </>
        )}
      </Modal>

      <Modal
        title="批量加入 Team 空间"
        open={batchTeamInviteOpen}
        onCancel={() => setBatchTeamInviteOpen(false)}
        okText="开始批量加入"
        cancelText="取消"
        onOk={() => {
          const trimmed = batchTeamInviteLink.trim()
          if (!trimmed) {
            message.warning('请输入 Team 邀请链接或邀请码')
            return
          }
          try { localStorage.setItem('chatgpt_team_invite_link', trimmed) } catch { /* ignore */ }
          setBatchTeamInviteOpen(false)
          void handleBatchStatusSync('join_team_invite', batchTeamInviteScope, {
            invite_link: trimmed,
            request_seat_if_full: batchTeamInviteRequestSeat,
          })
        }}
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Alert
            type="info"
            showIcon
            message={
              batchTeamInviteScope === 'selected'
                ? `将为所选 ${selectedRowKeys.length} 个账号加入指定 Team 空间`
                : `将为当前筛选的 ${total} 个账号加入指定 Team 空间`
            }
            description="使用各账号自身的 access_token 和代理依次调用官方邀请链接接口加入空间。"
          />
          <Input
            allowClear
            value={batchTeamInviteLink}
            onChange={(e) => setBatchTeamInviteLink(e.target.value)}
            placeholder="https://chatgpt.com/invite#AbCd-1234"
          />
          <Space align="center">
            <Switch checked={batchTeamInviteRequestSeat} onChange={setBatchTeamInviteRequestSeat} size="small" />
            <Text type="secondary" style={{ fontSize: 12 }}>席位已满时自动提交席位申请（request-seat）</Text>
          </Space>
        </Space>
      </Modal>
      <CockpitToolsPushModal
        target={cockpitPushTarget}
        onClose={() => setCockpitPushTarget(null)}
        onDone={load}
      />
    </div>
  )
}
