import { useState } from 'react'
import { App, ConfigProvider, Form, Input, Button } from 'antd'
import { LockOutlined, SafetyCertificateOutlined, ArrowRightOutlined, CheckOutlined, SunOutlined, MoonOutlined } from '@ant-design/icons'
import { isSafeReturnPath, setToken } from '@/lib/utils'
import { applyThemeVars, darkTheme, lightTheme, getThemeMode } from '@/theme'
import { Brand } from '@/components/Workspace'

type Step = 'password' | '2fa'

const loginDestination=()=>{
  const path=new URLSearchParams(window.location.search).get('returnTo')||''
  return isSafeReturnPath(path)?path:'/'
}

function LoginContent({ toggleTheme }: { toggleTheme: () => void }) {
  const { message } = App.useApp()
  const [step, setStep] = useState<Step>('password')
  const [tempToken, setTempToken] = useState('')
  const [loading, setLoading] = useState(false)

  const handleLogin = async (values: { password: string }) => {
    setLoading(true)
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: values.password }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || '登录失败')
      if (data.requires_2fa) {
        setTempToken(data.temp_token)
        setStep('2fa')
      } else {
        setToken(data.access_token)
        window.location.href = loginDestination()
      }
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setLoading(false)
    }
  }

  const handleTotp = async (values: { code: string }) => {
    setLoading(true)
    try {
      const res = await fetch('/api/auth/verify-totp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ temp_token: tempToken, code: values.code }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || '验证失败')
      setToken(data.access_token)
      window.location.href = loginDestination()
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setLoading(false)
    }
  }


  return <div className="login-layout">
    <section className="login-story"><Brand /><div className="login-story-content"><span className="login-eyebrow">ONE WORKSPACE. EVERY ACCOUNT.</span><h1>每一项任务，<br />都井然有序。</h1><p>把账号、任务和服务连接到同一个工作空间。<br />更少的切换，更清晰的掌控。</p><div className="login-workflow" aria-hidden="true"><div className="workflow-line"><span>01</span><div><strong>连接服务</strong><small>邮箱与代理配置</small></div><CheckOutlined /></div><div className="workflow-line"><span>02</span><div><strong>管理任务</strong><small>集中查看执行进度</small></div><CheckOutlined /></div><div className="workflow-line"><span>03</span><div><strong>整理账号</strong><small>统一管理与导出</small></div><ArrowRightOutlined /></div></div></div><div className="login-story-footer">BAI CONSOLE <span>为专注而设计</span></div></section>
    <section className="login-form-section"><Button type="text" className="login-theme-button" aria-label="切换主题" onClick={toggleTheme} icon={getThemeMode() === 'light' ? <MoonOutlined /> : <SunOutlined />} /><div className="login-form-wrap"><div className="login-mobile-brand"><Brand /></div><div className="login-lock">{step === '2fa' ? <SafetyCertificateOutlined /> : <LockOutlined />}</div><div className="eyebrow">{step === '2fa' ? 'VERIFY YOUR IDENTITY' : 'WELCOME BACK'}</div><h2>{step === '2fa' ? '再验证一步' : '欢迎回到工作空间'}</h2><p className="login-description">{step === '2fa' ? '输入验证器中的 6 位验证码，完成登录。' : '输入管理员访问密码，继续管理你的账号与任务。'}</p>
    {step === 'password' ? <Form layout="vertical" onFinish={handleLogin} requiredMark={false}><Form.Item name="password" label="访问密码" rules={[{required:true,message:'请输入访问密码'}]}><Input.Password prefix={<LockOutlined />} placeholder="请输入访问密码" size="large" autoComplete="current-password" /></Form.Item><Button type="primary" htmlType="submit" block size="large" loading={loading}>进入工作空间<ArrowRightOutlined /></Button></Form> : <Form layout="vertical" onFinish={handleTotp} requiredMark={false}><Form.Item name="code" label="验证器验证码" rules={[{required:true,message:'请输入验证码'},{pattern:/^\d{6}$/,message:'请输入 6 位数字'}]}><Input prefix={<SafetyCertificateOutlined />} placeholder="000000" size="large" maxLength={6} inputMode="numeric" autoComplete="one-time-code" className="totp-input" /></Form.Item><Button type="primary" htmlType="submit" block size="large" loading={loading}>验证并登录<ArrowRightOutlined /></Button><Button block type="link" onClick={() => {setStep('password');setTempToken('')}} style={{marginTop:12}}>返回密码登录</Button></Form>}
    <div className="login-security-note"><SafetyCertificateOutlined />仅限已授权的管理员访问</div></div><footer className="login-form-footer">BAI · 账号管理工作空间</footer></section>
  </div>
}

export default function Login() {
  const [mode,setMode] = useState(getThemeMode)
  const toggleTheme = () => {const next=mode === 'light' ? 'dark' : 'light';setMode(next);localStorage.setItem('theme',next);applyThemeVars(next)}
  return <ConfigProvider theme={mode === 'light' ? lightTheme : darkTheme}><App><LoginContent toggleTheme={toggleTheme} /></App></ConfigProvider>
}
