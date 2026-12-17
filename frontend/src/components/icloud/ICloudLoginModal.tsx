import { useEffect, useState } from 'react'
import {
  Alert,
  App,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Select,
  Space,
  Steps,
  Typography,
} from 'antd'
import {
  cancelICloudLogin,
  completeICloudLogin,
  getICloudLoginState,
  resendICloudLoginCode,
  sendICloudLoginSMS,
  startICloudLogin,
  verifyICloudLogin,
  type ICloudAccount,
  type ICloudLoginPayload,
  type ICloudLoginState,
} from '@/api/icloud'
import { DEFAULT_ICLOUD_IMAP_HOST, DEFAULT_ICLOUD_IMAP_PORT, ICLOUD_REGION_OPTIONS } from '@/lib/icloud'

const { Text, Paragraph } = Typography

const DELIVERY_HINTS: Record<string, string> = {
  trusted_devices: '验证码已推送到该 Apple ID 的受信任设备。',
  sms: '验证码已通过短信发送到受信任手机号。',
  sms_selection_required: '该账号没有受信任设备，请先选择接收验证码的手机号。',
}

interface Props {
  open: boolean
  onClose: () => void
  onCompleted: (account: ICloudAccount) => void
  initialAccount?:ICloudAccount|null
}

export function ICloudLoginModal({ open, onClose, onCompleted,initialAccount }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<ICloudLoginPayload>()
  const [login, setLogin] = useState<ICloudLoginState | null>(null)
  const [code, setCode] = useState('')
  const [phoneId, setPhoneId] = useState<number | undefined>()
  const [busy, setBusy] = useState(false)
  const [error,setError]=useState('')

  useEffect(() => {
    if (open) {
      form.resetFields()
      if(initialAccount)form.setFieldsValue({email:initialAccount.email,display_name:initialAccount.display_name,region:initialAccount.region})
      setLogin(null)
      setCode('')
      setPhoneId(undefined)
      setError('')
    }
  }, [open, form,initialAccount])

  const finish = (state: ICloudLoginState) => {
    if (state.status !== 'completed' || !state.account) {
      setLogin(state)
      return
    }
    message.success(`iCloud 主号 ${state.account.email} 登录成功`)
    onCompleted(state.account)
    onClose()
  }

  const run = async (action: () => Promise<ICloudLoginState>, successText?: string) => {
    setBusy(true)
    setError('')
    try {
      const state = await action()
      if (successText && state.status !== 'completed') message.success(successText)
      finish(state)
    } catch (error) {
      setError((error as Error).message)
      if(login){
        try{
          const current=await getICloudLoginState(login.login_id)
          setLogin(current)
          if(current.status==='completed'||current.code_verified)setCode('')
        }catch{/* Keep the original operation error. */}
      }
    } finally {
      setBusy(false)
    }
  }

  const submitCredentials = async () => {
    const values = await form.validateFields()
    await run(() => startICloudLogin(values))
  }

  const cancel = () => {
    if(busy)return
    if (login) {
      cancelICloudLogin(login.login_id).catch(() => {})
    }
    onClose()
  }

  const phones = login?.trusted_phone_numbers ?? []
  const needsPhoneChoice = login?.delivery === 'sms_selection_required'
  const readyToSave=login?.status==='completed'
  const canContinue=!!login?.code_verified
  const officialAction=!!login?.official_action_required
  const officialHome=login?.region==='china'?'https://www.icloud.com.cn/':'https://www.icloud.com/'

  return (
    <Modal
      open={open}
      onCancel={cancel}
      title="Apple ID 应用内登录"
      width={560}
      destroyOnHidden
      maskClosable={!busy}
      closable={!busy}
      footer={
        login ? (
          <Space>
            <Button disabled={busy} onClick={cancel}>取消</Button>
            {!needsPhoneChoice && !readyToSave && !canContinue && (
              <Button disabled={busy} onClick={() => run(() => resendICloudLoginCode(login.login_id), '验证码已重新发送')}>
                重新发送
              </Button>
            )}
            <Button
              type="primary"
              loading={busy}
              disabled={!readyToSave&&!canContinue&&(needsPhoneChoice || code.trim().length !== 6)}
              onClick={() => run(() => readyToSave?completeICloudLogin(login.login_id):verifyICloudLogin(login.login_id, code.trim()))}
            >
              {readyToSave?'重试保存':canContinue?'继续登录':'验证并保存'}
            </Button>
          </Space>
        ) : (
          <Space>
            <Button disabled={busy} onClick={cancel}>取消</Button>
            <Button type="primary" loading={busy} onClick={submitCredentials}>
              登录
            </Button>
          </Space>
        )
      }
    >
      <Steps
        size="small"
        current={readyToSave||canContinue?2:login?1:0}
        items={[{ title: '填写账号' }, { title: '双重认证' }, {title:'校验与保存'}]}
        style={{ marginBottom: 20 }}
      />
      {error&&<Alert type="error" showIcon message={error} style={{marginBottom:16}}/>}
      {readyToSave&&<Alert type="success" showIcon message="Apple 安全验证已完成，可直接重试保存，无需重新发送验证码。" style={{marginBottom:16}}/>}
      {canContinue&&!readyToSave&&<Alert type={officialAction?'warning':'info'} showIcon
        message={officialAction?'验证码已通过，等待你在 iCloud 官网完成确认':'验证码已通过，可以继续完成登录'}
        description={<Space direction="vertical" style={{marginTop:8}}>
          {officialAction&&<><Text>在官网登录同一个 Apple ID，阅读并处理服务条款或账号提示，然后返回此窗口点击“继续登录”。</Text>
            <Button href={officialHome} target="_blank" rel="noopener noreferrer">打开{login?.region==='china'?'中国区 ':''}iCloud 官网</Button></>}
          <Text type="secondary">继续时沿用当前会话；会话有效期为 10 分钟，过期后需重新登录。</Text>
        </Space>} style={{marginBottom:16}}/>}

      {!login && (
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            region: 'global',
            imap_host: DEFAULT_ICLOUD_IMAP_HOST,
            imap_port: DEFAULT_ICLOUD_IMAP_PORT,
          }}
        >
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="Apple ID 密码只参与本次登录握手，不会保存；收件使用单独生成的“应用专用密码”。"
          />
          <Form.Item name="email" label="Apple ID" rules={[{ required: true, message: '请输入 Apple ID' }]}>
            <Input placeholder="owner@icloud.com" autoComplete="off" />
          </Form.Item>
          <Form.Item
            name="password"
            label="Apple ID 密码"
            rules={[{ required: true, message: '请输入 Apple ID 密码' }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="imap_password"
            label="IMAP 应用专用密码"
            extra="在 Apple 账号页面单独生成，用于连接 iCloud IMAP 收件"
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="region" label="账号区域">
            <Select options={ICLOUD_REGION_OPTIONS} />
          </Form.Item>
          <Form.Item name="display_name" label="备注名称（可选）">
            <Input placeholder="主号备注" />
          </Form.Item>
          <Space size={16}>
            <Form.Item name="imap_host" label="IMAP 服务器">
              <Input style={{ width: 220 }} />
            </Form.Item>
            <Form.Item name="imap_port" label="端口">
              <InputNumber min={1} max={65535} />
            </Form.Item>
          </Space>
        </Form>
      )}

      {login && !readyToSave && !canContinue && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Alert type="info" showIcon message={DELIVERY_HINTS[login.delivery] ?? '请输入受信任设备上的验证码。'} />

          {needsPhoneChoice ? (
            <>
              <Radio.Group value={phoneId} onChange={(event) => setPhoneId(event.target.value)}>
                <Space direction="vertical">
                  {phones.map((phone) => (
                    <Radio key={phone.id} value={phone.id}>
                      {phone.number}
                    </Radio>
                  ))}
                </Space>
              </Radio.Group>
              <Button
                type="primary"
                loading={busy}
                disabled={phoneId === undefined}
                onClick={() =>
                  run(() => sendICloudLoginSMS(login.login_id, phoneId as number), '短信验证码已发送')
                }
              >
                发送短信验证码
              </Button>
            </>
          ) : (
            <>
              <Input
                size="large"
                maxLength={6}
                value={code}
                placeholder="6 位验证码"
                onChange={(event) => setCode(event.target.value.replace(/\D/g, ''))}
                style={{ letterSpacing: 8, textAlign: 'center' }}
              />
              {phones.length > 0 && (
                <Paragraph type="secondary" style={{ marginBottom: 0 }}>
                  收不到推送？改用短信：
                  <Space wrap style={{ marginLeft: 8 }}>
                    {phones.map((phone) => (
                      <Button
                        key={phone.id}
                        size="small"
                        disabled={busy}
                        onClick={() =>
                          run(() => sendICloudLoginSMS(login.login_id, phone.id), '短信验证码已发送')
                        }
                      >
                        {phone.number}
                      </Button>
                    ))}
                  </Space>
                </Paragraph>
              )}
              <Text type="secondary">登录会话 10 分钟内有效，超时后需要重新登录。</Text>
            </>
          )}
        </Space>
      )}
    </Modal>
  )
}
