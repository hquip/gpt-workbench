import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Button, Form, Input, Segmented, Select, Space, Switch, Tag, Typography, type FormInstance } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import { apiFetch } from '@/lib/utils'

const { Text } = Typography

export interface ProxyPoolItem {
  id: number
  url: string
  region?: string
  success_count?: number
  fail_count?: number
  is_active: boolean
}

export type ProxySelectMode = 'pool_auto' | 'pool_pick' | 'manual'

interface ParsedProxyMeta {
  hostPort: string
  scheme: string
  country: string
  rotatable: boolean
}

function parseProxyMeta(rawUrl: string, region?: string): ParsedProxyMeta {
  const value = String(rawUrl || '').trim()
  let scheme = 'http'
  let hostPort = value
  let password = ''
  try {
    const u = new URL(value.includes('://') ? value : `http://${value}`)
    scheme = u.protocol.replace(/:$/, '')
    hostPort = u.port ? `${u.hostname}:${u.port}` : u.hostname
    password = decodeURIComponent(u.password || '')
  } catch {
    hostPort = value.replace(/^[a-z0-9+.-]+:\/\/[^@]*@/i, '')
  }
  const stickyMatch = password.match(/^.+?-([A-Za-z]{2})-(\d{4,16})(?:-(\d+[smhdSMHD]))?$/)
  const country = (region || '').trim().toUpperCase() || (stickyMatch ? stickyMatch[1].toUpperCase() : '')
  return {
    scheme,
    hostPort,
    country,
    rotatable: Boolean(stickyMatch),
  }
}

export function parseManualProxyLines(raw: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const line of String(raw || '').split(/\r?\n/)) {
    const trimmed = line.trim()
    if (!trimmed || seen.has(trimmed)) continue
    seen.add(trimmed)
    out.push(trimmed)
  }
  return out
}

export function RegistrationProxySelect({ form }: { form: FormInstance }) {
  const [poolProxies, setPoolProxies] = useState<ProxyPoolItem[]>([])
  const [loading, setLoading] = useState(false)

  const proxyMode: ProxySelectMode = Form.useWatch('proxy_mode', form) || 'pool_auto'
  const selectedIds: number[] = Form.useWatch('proxy_ids', form) || []
  const manualText: string = Form.useWatch('proxy', form) || ''
  const onePerAccount: boolean = Boolean(Form.useWatch('one_proxy_per_account', form))
  const rawCount = Form.useWatch('count', form)
  const count = Math.max(1, Number(rawCount) || 1)

  const loadProxies = useCallback(async () => {
    setLoading(true)
    try {
      const data = await apiFetch('/proxies')
      setPoolProxies(Array.isArray(data) ? data : [])
    } catch {
      setPoolProxies([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadProxies()
  }, [loadProxies])

  const activePool = useMemo(() => poolProxies.filter((p) => p.is_active), [poolProxies])

  const options = useMemo(
    () =>
      poolProxies.map((p) => {
        const meta = parseProxyMeta(p.url, p.region)
        const searchText = `#${p.id} ${meta.country} ${meta.hostPort} ${p.region || ''}`.toLowerCase()
        return {
          value: p.id,
          searchText,
          label: (
            <Space size={6} wrap>
              <span>#{p.id}</span>
              {meta.country && <Tag color="blue" style={{ marginInlineEnd: 0 }}>{meta.country}</Tag>}
              <span>{meta.hostPort}</span>
              {meta.rotatable && <Tag color="cyan" style={{ marginInlineEnd: 0 }}>动态会话</Tag>}
              {!p.is_active && <Tag color="default" style={{ marginInlineEnd: 0 }}>已停用</Tag>}
              <Text type="secondary" style={{ fontSize: 12 }}>
                成{p.success_count ?? 0}/败{p.fail_count ?? 0}
              </Text>
            </Space>
          ),
        }
      }),
    [poolProxies],
  )

  const candidateAnalysis = useMemo(() => {
    let urls: { url: string; region?: string }[] = []
    if (proxyMode === 'pool_pick') {
      const byId = new Map(poolProxies.map((p) => [p.id, p]))
      urls = selectedIds
        .map((id) => byId.get(id))
        .filter((p): p is ProxyPoolItem => Boolean(p))
        .map((p) => ({ url: p.url, region: p.region }))
    } else if (proxyMode === 'manual') {
      urls = parseManualProxyLines(manualText).map((url) => ({ url }))
    } else {
      urls = activePool.map((p) => ({ url: p.url, region: p.region }))
    }
    const metas = urls.map((u) => parseProxyMeta(u.url, u.region))
    const rotatableCount = metas.filter((m) => m.rotatable).length
    return { total: urls.length, rotatableCount }
  }, [proxyMode, poolProxies, selectedIds, manualText, activePool])

  const insufficientStatic =
    onePerAccount &&
    candidateAnalysis.rotatableCount === 0 &&
    candidateAnalysis.total > 0 &&
    candidateAnalysis.total < count

  const emptyWhenExclusive = onePerAccount && candidateAnalysis.total === 0

  return (
    <Form.Item
      label={
        <Space size={8} wrap>
          <span>代理（可选）</span>
          <Link to="/proxies" style={{ fontSize: 12, fontWeight: 400 }}>
            管理代理池 ({activePool.length}/{poolProxies.length})
          </Link>
        </Space>
      }
      style={{ marginBottom: 18 }}
    >
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        <Space wrap size={12} style={{ width: '100%', justifyContent: 'space-between' }}>
          <Form.Item name="proxy_mode" noStyle initialValue="pool_auto">
            <Segmented
              options={[
                { value: 'pool_auto', label: `代理池自动 (${activePool.length})` },
                { value: 'pool_pick', label: '选择代理池 IP' },
                { value: 'manual', label: '手动输入' },
              ]}
            />
          </Form.Item>
          <Space size={8}>
            <Form.Item name="one_proxy_per_account" valuePropName="checked" noStyle initialValue={false}>
              <Switch size="small" />
            </Form.Item>
            <Text style={{ fontSize: 13 }}>一账号一代理 IP（不复用）</Text>
          </Space>
        </Space>

        {proxyMode === 'pool_pick' && (
          <Space.Compact style={{ width: '100%' }}>
            <Form.Item name="proxy_ids" noStyle>
              <Select
                mode="multiple"
                allowClear
                showSearch
                loading={loading}
                placeholder="从代理池选择一个或多个 IP（支持按地区/地址搜索）"
                options={options}
                filterOption={(input, opt) =>
                  String((opt as any)?.searchText || '').includes(input.trim().toLowerCase())
                }
                style={{ width: '100%' }}
                maxTagCount="responsive"
              />
            </Form.Item>
            <Button
              onClick={() => form.setFieldValue('proxy_ids', activePool.map((p) => p.id))}
              disabled={activePool.length === 0}
            >
              全选可用
            </Button>
            <Button icon={<ReloadOutlined />} loading={loading} onClick={loadProxies} title="刷新代理池" />
          </Space.Compact>
        )}

        {proxyMode === 'manual' && (
          <Form.Item name="proxy" noStyle>
            <Input.TextArea
              autoSize={{ minRows: 1, maxRows: 4 }}
              placeholder="输入代理地址，支持多行（每行一条），如 socks5://user:pass@host:port"
            />
          </Form.Item>
        )}

        {proxyMode === 'pool_auto' && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            {activePool.length > 0
              ? `未指定固定代理时，默认按顺序轮询代理池中 ${activePool.length} 条已启用代理。`
              : '代理池暂无已启用代理，将直连执行；可在「代理网络」页面添加代理。'}
          </Text>
        )}

        {onePerAccount && (
          <Text
            type={insufficientStatic || emptyWhenExclusive ? 'warning' : 'success'}
            style={{ fontSize: 12 }}
          >
            {emptyWhenExclusive
              ? '已开启「一账号一代理 IP」，但当前未选择/无可用代理，提交时将被拦截。'
              : insufficientStatic
                ? `已开启「一账号一代理 IP」，当前仅 ${candidateAnalysis.total} 条静态代理，少于批量数量 ${count}（提交时将拦截以防复用，请多选代理或改用动态会话代理）。`
                : candidateAnalysis.rotatableCount > 0
                  ? `已开启「一账号一代理 IP」：包含 ${candidateAnalysis.rotatableCount} 条动态会话模板，每个账号及重试均会自动轮换独立出口 IP。`
                  : `已开启「一账号一代理 IP」：将从 ${candidateAnalysis.total} 条代理中为 ${count} 个账号 1 对 1 独享分配，绝不复用。`}
          </Text>
        )}
      </Space>
    </Form.Item>
  )
}
