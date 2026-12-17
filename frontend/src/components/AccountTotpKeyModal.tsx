import { useEffect, useMemo, useRef, useState } from 'react'
import { Alert, App, Button, Checkbox, Input, Modal, Space, Tag, Typography } from 'antd'
import { apiFetch } from '@/lib/utils'
import { parseTotpEnrollment, readTotpQr, TOTP_PERIOD } from '@/lib/totpEnrollment'

export type AccountTotpKeyTarget =
  | { mode: 'single'; id: number; email: string }
  | { mode: 'batch' }

type BatchResult = {
  updated: number
  unchanged: number
  errors: { line: number; message: string }[]
}

export function AccountTotpKeyModal({ target, onClose, onSaved }: {
  target: AccountTotpKeyTarget
  onClose: () => void
  onSaved: () => void
}) {
  const { message } = App.useApp()
  const [value, setValue] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [batchResult, setBatchResult] = useState<BatchResult>()
  const [readingQr, setReadingQr] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [now, setNow] = useState(Date.now)
  const fileInput = useRef<HTMLInputElement>(null)
  const single = target.mode === 'single'
  const { enrollment, inputError } = useMemo(() => {
    if (!single || !value.trim()) return {}
    try {
      return { enrollment: parseTotpEnrollment(value) }
    } catch (cause) {
      return { inputError: cause instanceof Error ? cause.message : '无法识别设置密钥' }
    }
  }, [single, value])

  useEffect(() => {
    if (!enrollment) return
    const sync = () => setNow(Date.now())
    sync()
    const timer = window.setInterval(sync, 250)
    document.addEventListener('visibilitychange', sync)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [enrollment])

  const changeDraft = (next: string) => {
    setValue(next)
    setNow(Date.now())
    setConfirmed(false)
    setError('')
  }

  const decodeQr = async (file: File) => {
    if (saving || readingQr) return
    setReadingQr(true)
    setConfirmed(false)
    setError('')
    try {
      const uri = await readTotpQr(file)
      parseTotpEnrollment(uri)
      changeDraft(uri)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '二维码识别失败')
    } finally {
      setReadingQr(false)
    }
  }

  const copyCode = async () => {
    if (!enrollment) return
    const timestamp = Date.now()
    setNow(timestamp)
    try {
      await navigator.clipboard.writeText(enrollment.generator.generate({ timestamp }))
      message.success('验证码已复制')
    } catch {
      message.error('复制失败，请手动输入验证码')
    }
  }

  const canSave = single ? Boolean(enrollment && confirmed && !readingQr) : Boolean(value.trim())


  const save = async () => {
    if (!canSave || saving) return
    setSaving(true)
    setError('')
    setBatchResult(undefined)
    try {
      if (target.mode === 'single') {
        if (!enrollment) return
        const result = await apiFetch('/accounts/' + target.id + '/totp-key', {
          method: 'PUT',
          body: JSON.stringify({ secret: enrollment.key }),
        })
        message.success(result.updated ? '2FA 密钥已更新' : '密钥与已保存的相同')
        onSaved()
        onClose()
      } else {
        const lines = value.trimEnd().split(/\r?\n/)
        const result: BatchResult = await apiFetch('/accounts/batch-totp-keys', {
          method: 'POST',
          body: JSON.stringify({ lines }),
        })
        setValue(lines.map((line, index) => result.errors.some(item => item.line === index + 1) ? line : '').join('\n').trimEnd())
        setBatchResult(result)
        if (result.updated) onSaved()
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open
      title={target.mode === 'single' ? '修改 2FA 密钥' : '批量修改 2FA 密钥'}
      onCancel={onClose}
      onOk={save}
      okText={single ? "保存新密钥" : "保存"}
      cancelText="关闭"
      confirmLoading={saving}
      okButtonProps={{ disabled: !canSave }}
      cancelButtonProps={{ disabled: saving }}
      closable={!saving}
      keyboard={!saving}
      maskClosable={false}
    >
      <Space
        direction="vertical"
        style={{ width: '100%' }}
        onPaste={event => {
          if (!single) return
          const image = Array.from(event.clipboardData.files).find(file => file.type.startsWith('image/'))
          if (image) {
            event.preventDefault()
            void decodeQr(image)
          }
        }}
      >
        <Typography.Text type="secondary">
          {single ? '在 ChatGPT 开启新验证器后，粘贴设置密钥或选择二维码截图。识别和出码都在当前浏览器完成。' : '保存你已有的验证器密钥。更换 ChatGPT 上的验证器请在官网的安全设置操作。'}
        </Typography.Text>
        {target.mode === 'single' ? (
          <>
            <Typography.Text>{target.email}</Typography.Text>
            <Input.Password
              aria-label="新 2FA 密钥"
              placeholder="粘贴 Base32 设置密钥或验证器链接"
              autoComplete="off"
              value={value}
              disabled={saving || readingQr}
              onChange={event => changeDraft(event.target.value)}
            />
            <input ref={fileInput} type="file" accept="image/*" hidden
              onChange={event => {
                const file = event.currentTarget.files?.[0]
                event.currentTarget.value = ''
                if (file) void decodeQr(file)
              }} />
            <Button onClick={() => fileInput.current?.click()} loading={readingQr} disabled={saving}>
              选择二维码截图
            </Button>
            {inputError && <Alert type="warning" showIcon message={inputError} />}
            {enrollment && (
              <Space direction="vertical">
                {enrollment.label && <Typography.Text type="secondary">验证器标识 {enrollment.label}</Typography.Text>}
                <Space wrap>
                  <Typography.Text aria-label="新 2FA 验证码" code style={{ fontSize: 22, letterSpacing: 3 }}>
                    {enrollment.generator.generate({ timestamp: now })}
                  </Typography.Text>
                  <Tag>剩余 {TOTP_PERIOD - Math.floor(now / 1000) % TOTP_PERIOD} 秒</Tag>
                  <Button onClick={copyCode} size="small" disabled={readingQr}>复制验证码</Button>
                </Space>
                <Checkbox checked={confirmed} disabled={saving || readingQr}
                  onChange={event => setConfirmed(event.target.checked)}>
                  我已在 ChatGPT 验证此验证码
                </Checkbox>
              </Space>
            )}
          </>
        ) : (
          <Input.TextArea
            aria-label="批量 2FA 密钥"
            placeholder="每行一个，格式为 邮箱----2FA密钥"
            rows={7}
            autoComplete="off"
            spellCheck={false}
            value={value}
            disabled={saving}
            onChange={event => setValue(event.target.value)}
          />
        )}
        {error && <Alert type="error" showIcon message={error} />}
        {batchResult && (
          <Alert
            type={batchResult.errors.length ? 'warning' : 'success'}
            showIcon
            message={'已更新 ' + batchResult.updated + ' 条，密钥相同 ' + batchResult.unchanged + ' 条，失败 ' + batchResult.errors.length + ' 条'}
            description={batchResult.errors.length > 0 && (
              <ul style={{ margin: 0, maxHeight: 180, overflow: 'auto' }}>
                {batchResult.errors.map(item => <li key={item.line}>第 {item.line} 行：{item.message}</li>)}
              </ul>
            )}
          />
        )}
      </Space>
    </Modal>
  )
}
