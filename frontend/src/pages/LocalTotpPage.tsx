import { useEffect, useMemo, useState } from 'react'
import { App, Button, Card, Col, Empty, Input, Row, Space, Tag, Typography } from 'antd'
import { CopyOutlined, DeleteOutlined } from '@ant-design/icons'
import { PageHeader } from '@/components/Workspace'
import { parseTotpEnrollment, TOTP_PERIOD } from '@/lib/totpEnrollment'

type LocalTotpItem = {
  id: number
  label: string
  generator: ReturnType<typeof parseTotpEnrollment>['generator']
}

function parseLines(value: string) {
  const items: LocalTotpItem[] = []
  const errors: string[] = []
  value.split(/\r?\n/).forEach((line, index) => {
    const raw = line.trim()
    if (!raw) return
    const separator = raw.indexOf('|')
    const label = separator >= 0 ? raw.slice(0, separator).trim() : ''
    const input = separator >= 0 ? raw.slice(separator + 1).trim() : raw
    try {
      const parsed = parseTotpEnrollment(input)
      items.push({ id: index, label: label || parsed.label || `第 ${index + 1} 行`, generator: parsed.generator })
    } catch (error) {
      errors.push(`第 ${index + 1} 行：${error instanceof Error ? error.message : '密钥格式无效'}`)
    }
  })
  return { items, errors }
}

export default function LocalTotpPage() {
  const { message } = App.useApp()
  const [input, setInput] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const { items, errors } = useMemo(() => parseLines(input), [input])

  useEffect(() => {
    if (!items.length) return
    const syncTime = () => setNow(Date.now())
    const timer = window.setInterval(syncTime, 250)
    document.addEventListener('visibilitychange', syncTime)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', syncTime)
    }
  }, [items])

  const seconds = TOTP_PERIOD - Math.floor(now / 1000) % TOTP_PERIOD
  const copy = async (selected: LocalTotpItem[]) => {
    const timestamp = Date.now()
    setNow(timestamp)
    const codes = selected.map(item => item.generator.generate({ timestamp }))
    const text = selected.length === 1 ? codes[0] : selected.map((item, index) => `${item.label}|${codes[index]}`).join('\n')
    try {
      await navigator.clipboard.writeText(text)
      message.success('验证码已复制')
    } catch {
      message.error('复制失败，请手动输入')
    }
  }

  return (
    <div className="local-totp-page">
      <PageHeader title="2FA 本地验证" description="批量生成 6 位验证码，每 30 秒刷新。密钥只在当前页面内存中使用。" />

      <Card className="local-totp-input-card" bordered={false}>
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          <div>
            <label htmlFor="local-totp-secrets"><Typography.Text strong>2FA 密钥</Typography.Text></label>
            <div><Typography.Text type="secondary">每行一个密钥，也支持「名称|密钥」和 otpauth 链接，密钥中的空格会自动忽略。</Typography.Text></div>
          </div>
          <Input.TextArea
            id="local-totp-secrets"
            value={input}
            onChange={event => {
              setInput(event.target.value)
              setNow(Date.now())
            }}
            placeholder={'一行一个密钥，密钥里的空格不用管\n想加名字就这样写：小号1|JBSW Y3DP EHPK 3PXP'}
            rows={7}
            autoComplete="off"
            spellCheck={false}
            style={{ fontFamily: 'SFMono-Regular, Menlo, Monaco, Consolas, monospace' }}
          />
          <Space wrap>
            <Button type="primary" icon={<CopyOutlined />} disabled={!items.length} onClick={() => void copy(items)}>复制全部验证码</Button>
            <Button icon={<DeleteOutlined />} onClick={() => setInput('')} disabled={!input}>清空</Button>
            {items.length > 0 && <Typography.Text type="secondary">共 {items.length} 个验证码，{seconds} 秒后刷新</Typography.Text>}
          </Space>
        </Space>
      </Card>

      {errors.length > 0 && <Card className="local-totp-error-card" size="small" title="无法识别的行">
        <Space direction="vertical">{errors.map(error => <Typography.Text type="danger" key={error}>{error}</Typography.Text>)}</Space>
      </Card>}

      {items.length === 0 ? (
        <Card className="local-totp-result-card"><Empty description="粘贴密钥后会在这里显示验证码" /></Card>
      ) : (
        <Row gutter={[18, 18]}>
          {items.map(item => {
            const code = item.generator.generate({ timestamp: now })
            return <Col xs={24} md={12} xl={8} key={item.id}>
              <Card className="local-totp-code-card" bordered={false}>
                <Space direction="vertical" size={10} style={{ width: '100%' }}>
                  <Space style={{ width: '100%', justifyContent: 'space-between' }}>
                    <Typography.Text strong ellipsis={{ tooltip: item.label }}>{item.label}</Typography.Text>
                    <Tag color="green">剩余 {seconds} 秒</Tag>
                  </Space>
                  <Space align="center">
                    <Typography.Text className="local-totp-code">{code}</Typography.Text>
                    <Button type="text" icon={<CopyOutlined />} aria-label={`复制 ${item.label} 验证码`} onClick={() => void copy([item])} />
                  </Space>
                </Space>
              </Card>
            </Col>
          })}
        </Row>
      )}
    </div>
  )
}
