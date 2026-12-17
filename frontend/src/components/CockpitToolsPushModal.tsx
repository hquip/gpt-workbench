import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Switch, Tag, Typography, message } from 'antd'
import { CheckCircleOutlined, CopyOutlined, LinkOutlined, SendOutlined, SyncOutlined } from '@ant-design/icons'
import { apiFetch } from '@/lib/utils'

const { Text } = Typography

export interface CockpitToolsPushTarget {
  mode: 'single' | 'batch'
  count: number
  label?: string
  accountIds?: number[]
  filters?: {
    all_filtered: true
    email?: string
    status?: string
    plus_status?: string
    team_status?: string
    created_at_start?: string
    created_at_end?: string
  }
  autoTrigger?: boolean
}

interface PushResult {
  ticket_id: string
  deep_link: string
  import_url: string
  expires_in: number
  count: number
  total: number
  skipped: Array<{ id: number; email: string; reason: string }>
  emails: string[]
  group_name: string
  tags: string[]
  include_secrets: boolean
  activate: boolean
  bundle_json: string
}

interface TicketStatus {
  exists: boolean
  expired: boolean
  fetched: boolean
  fetch_count: number
  fetched_at: string | null
  count: number
  remaining_seconds: number
}

function launchDesktopProtocol(url: string) {
  const link = document.createElement('a')
  link.href = url
  link.style.display = 'none'
  document.body.appendChild(link)
  link.click()
  window.setTimeout(() => {
    try {
      document.body.removeChild(link)
    } catch {
      // ignore
    }
  }, 200)
}

export function CockpitToolsPushModal({
  target,
  onClose,
  onDone,
}: {
  target: CockpitToolsPushTarget | null
  onClose: () => void
  onDone?: () => void
}) {
  const [groupName, setGroupName] = useState('')
  const [tagsText, setTagsText] = useState('')
  const [includeSecrets, setIncludeSecrets] = useState(true)
  const [activate, setActivate] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<PushResult | null>(null)
  const [ticketStatus, setTicketStatus] = useState<TicketStatus | null>(null)
  const [errorText, setErrorText] = useState('')
  const autoTriggeredRef = useRef(false)
  const onDoneCalledRef = useRef(false)

  const executePush = async (
    currentTarget: CockpitToolsPushTarget,
    opts: { groupName: string; tagsText: string; includeSecrets: boolean; activate: boolean },
  ) => {
    setSubmitting(true)
    setErrorText('')
    try {
      const tags = opts.tagsText
        .replace(/，/g, ',')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)

      const payload: Record<string, unknown> = {
        group_name: opts.groupName.trim(),
        tags,
        include_secrets: opts.includeSecrets,
        activate: currentTarget.count === 1 ? opts.activate : false,
      }
      if (currentTarget.accountIds && currentTarget.accountIds.length > 0) {
        payload.account_ids = currentTarget.accountIds
      } else if (currentTarget.filters) {
        Object.assign(payload, currentTarget.filters)
      }

      const data = (await apiFetch('/cockpit-tools/push', {
        method: 'POST',
        body: JSON.stringify(payload),
      })) as PushResult

      setResult(data)
      setTicketStatus({
        exists: true,
        expired: false,
        fetched: false,
        fetch_count: 0,
        fetched_at: null,
        count: data.count,
        remaining_seconds: data.expires_in,
      })
      onDoneCalledRef.current = false
      launchDesktopProtocol(data.deep_link)
      message.success(`已生成 ${data.count} 个账号导入包，正在唤起 Cockpit Tools`)
    } catch (e) {
      const detail = e instanceof Error ? e.message : String(e)
      setErrorText(detail)
      message.error(`推送 Cockpit Tools 失败: ${detail}`)
    } finally {
      setSubmitting(false)
    }
  }

  useEffect(() => {
    if (!target) {
      setResult(null)
      setTicketStatus(null)
      setErrorText('')
      autoTriggeredRef.current = false
      onDoneCalledRef.current = false
      return
    }

    let cancelled = false
    setResult(null)
    setTicketStatus(null)
    setErrorText('')
    autoTriggeredRef.current = false
    onDoneCalledRef.current = false

    apiFetch('/cockpit-tools/defaults')
      .then((defaults) => {
        if (cancelled) return
        const nextGroup = String(defaults?.group_name || '')
        const nextTags = Array.isArray(defaults?.tags) ? defaults.tags.join(', ') : ''
        const nextSecrets = defaults?.include_secrets !== false
        const nextActivate = Boolean(defaults?.auto_activate)
        setGroupName(nextGroup)
        setTagsText(nextTags)
        setIncludeSecrets(nextSecrets)
        setActivate(nextActivate)

        if (target.autoTrigger && !autoTriggeredRef.current) {
          autoTriggeredRef.current = true
          void executePush(target, {
            groupName: nextGroup,
            tagsText: nextTags,
            includeSecrets: nextSecrets,
            activate: nextActivate,
          })
        }
      })
      .catch(() => {
        if (cancelled) return
        if (target.autoTrigger && !autoTriggeredRef.current) {
          autoTriggeredRef.current = true
          void executePush(target, {
            groupName: '',
            tagsText: '',
            includeSecrets: true,
            activate: false,
          })
        }
      })

    return () => {
      cancelled = true
    }
  }, [target])

  useEffect(() => {
    if (!target || !result?.ticket_id) return
    if (ticketStatus?.fetched || ticketStatus?.expired) return

    let disposed = false
    const poll = async () => {
      try {
        const st = (await apiFetch(`/cockpit-tools/ticket/${result.ticket_id}/status`)) as TicketStatus
        if (disposed) return
        setTicketStatus(st)
        if (st.fetched && !onDoneCalledRef.current) {
          onDoneCalledRef.current = true
          onDone?.()
        }
      } catch {
        // ignore transient poll errors
      }
    }

    const timer = window.setInterval(() => {
      void poll()
    }, 1500)

    return () => {
      disposed = true
      window.clearInterval(timer)
    }
  }, [target, result?.ticket_id, ticketStatus?.fetched, ticketStatus?.expired, onDone])

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text)
      message.success(`${label}已复制`)
    } catch {
      message.error(`复制${label}失败`)
    }
  }

  const title = target
    ? target.mode === 'single'
      ? `推送到 Cockpit Tools - ${target.label || ''}`
      : `批量推送到 Cockpit Tools（${target.count} 个账号）`
    : '推送到 Cockpit Tools'

  return (
    <Modal
      title={title}
      open={Boolean(target)}
      onCancel={onClose}
      width={560}
      maskClosable={false}
      footer={
        result ? (
          <Space wrap>
            <Button onClick={() => setResult(null)}>调整选项重试</Button>
            <Button
              icon={<CopyOutlined />}
              onClick={() => copyText(result.bundle_json, 'Codex JSON')}
            >
              复制 JSON
            </Button>
            <Button
              icon={<LinkOutlined />}
              onClick={() => copyText(result.deep_link, '协议链接')}
            >
              复制协议链接
            </Button>
            <Button
              type="primary"
              icon={<SendOutlined />}
              disabled={ticketStatus?.expired}
              onClick={() => launchDesktopProtocol(result.deep_link)}
            >
              重新唤起 Cockpit Tools
            </Button>
            <Button onClick={onClose}>关闭</Button>
          </Space>
        ) : (
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button
              type="primary"
              icon={<SendOutlined />}
              loading={submitting}
              disabled={!target || target.count <= 0}
              onClick={() =>
                target &&
                void executePush(target, {
                  groupName,
                  tagsText,
                  includeSecrets,
                  activate,
                })
              }
            >
              推送并唤起 Cockpit Tools
            </Button>
          </Space>
        )
      }
    >
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        {errorText ? <Alert type="error" showIcon message={errorText} /> : null}

        {!result ? (
          <>
            <Alert
              type="info"
              showIcon
              message={
                target?.mode === 'single'
                  ? `准备将 ${target.label} 推送到本机 Cockpit Tools（Codex 账号库）`
                  : `准备将 ${target?.count || 0} 个 ChatGPT 账号推送到本机 Cockpit Tools（Codex 账号库）`
              }
              description="后端会生成 5 分钟有效的一次性签名导入包，并通过 cockpit-tools:// 桌面协议自动唤起本机 Cockpit Tools 完成导入。"
            />

            <div>
              <Text strong style={{ display: 'block', marginBottom: 4 }}>
                目标分组名称（可选）
              </Text>
              <Input
                allowClear
                value={groupName}
                onChange={(e) => setGroupName(e.target.value)}
                placeholder="留空不分组，例如：自用 Team（Cockpit Tools 自动归入同名分组）"
              />
            </div>

            <div>
              <Text strong style={{ display: 'block', marginBottom: 4 }}>
                附加标签（可选）
              </Text>
              <Input
                allowClear
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
                placeholder="多个标签用英文逗号分隔，例如：register, team"
              />
            </div>

            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Space align="center">
                <Switch checked={includeSecrets} onChange={setIncludeSecrets} size="small" />
                <Text>同步账号密码、2FA 密钥与邮箱链接到 Cockpit Tools 备注</Text>
              </Space>
              {target?.count === 1 ? (
                <Space align="center">
                  <Switch checked={activate} onChange={setActivate} size="small" />
                  <Text>导入完成后自动在 Cockpit Tools 中切换激活该账号</Text>
                </Space>
              ) : null}
            </Space>
          </>
        ) : (
          <>
            {ticketStatus?.fetched ? (
              <Alert
                type="success"
                showIcon
                icon={<CheckCircleOutlined />}
                message={`Cockpit Tools 已成功拉取导入包（共 ${result.count} 个账号）`}
                description="桌面端正在或已完成导入，请切到 Cockpit Tools → Codex 页面查看结果。"
              />
            ) : ticketStatus?.expired ? (
              <Alert
                type="warning"
                showIcon
                message="本次导入包已过期"
                description="点击「调整选项重试」可重新生成新的签名导入链接，或直接复制 JSON 手动导入。"
              />
            ) : (
              <Alert
                type="info"
                showIcon
                icon={<SyncOutlined spin />}
                message={`已唤起 Cockpit Tools，等待客户端拉取导入包（剩余 ${ticketStatus?.remaining_seconds ?? result.expires_in}s）`}
                description="如浏览器弹出「打开 Cockpit Tools」确认框请点击允许；若未自动唤起，可点下方「重新唤起 Cockpit Tools」或复制 JSON 手动导入。"
              />
            )}

            <Space wrap size={[6, 6]}>
              <Tag color="blue">待导入 {result.count} 个</Tag>
              {result.group_name ? <Tag color="purple">分组: {result.group_name}</Tag> : null}
              {result.tags.map((tag) => (
                <Tag key={tag}>{tag}</Tag>
              ))}
              {result.include_secrets ? <Tag color="cyan">含密码 / 2FA</Tag> : null}
              {result.activate ? <Tag color="green">自动切换激活</Tag> : null}
            </Space>

            {result.skipped.length > 0 ? (
              <Alert
                type="warning"
                showIcon
                message={`已跳过 ${result.skipped.length} 个无可用凭证账号`}
                description={
                  <div style={{ maxHeight: 120, overflowY: 'auto', fontSize: 12 }}>
                    {result.skipped.map((item) => (
                      <div key={`${item.id}-${item.email}`}>
                        {item.email}: {item.reason}
                      </div>
                    ))}
                  </div>
                }
              />
            ) : null}
          </>
        )}
      </Space>
    </Modal>
  )
}
