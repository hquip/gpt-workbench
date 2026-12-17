import { BrowserRouter, Routes, Route, useLocation, useNavigate } from 'react-router-dom'
import { useState, useEffect, lazy, Suspense } from 'react'
import { App as AntdApp, ConfigProvider, Button, Spin, Drawer, Tooltip } from 'antd'
import { AppstoreOutlined, UserOutlined, SafetyCertificateOutlined, GlobalOutlined, HistoryOutlined, SettingOutlined, SunOutlined, MoonOutlined, LogoutOutlined, PlayCircleOutlined, CreditCardOutlined, PlusOutlined, MenuOutlined, CloudOutlined, RightOutlined, MenuFoldOutlined, MenuUnfoldOutlined,MailOutlined } from '@ant-design/icons'
import zhCN from 'antd/es/locale/zh_CN'
import { Brand } from '@/components/Workspace'
const LocalTotpPage = lazy(() => import('@/pages/LocalTotpPage'))
import { applyThemeVars, darkTheme, lightTheme, getThemeMode } from './theme'
import { apiFetch, clearToken, getToken, isSafeReturnPath, isTokenExpired } from '@/lib/utils'

const Dashboard = lazy(() => import('@/pages/Dashboard'))
const Accounts = lazy(() => import('@/pages/Accounts'))
const ICloudPage = lazy(() => import('@/pages/ICloud'))
const MailboxPool = lazy(() => import('@/pages/MailboxPool'))
const RegisterTaskPage = lazy(() => import('@/pages/RegisterTaskPage'))
const Proxies = lazy(() => import('@/pages/Proxies'))
const Settings = lazy(() => import('@/pages/Settings'))
const TaskHistory = lazy(() => import('@/pages/TaskHistory'))
const RunningTasks = lazy(() => import('@/pages/RunningTasks'))
const Payments = lazy(() => import('@/pages/Payments'))
const Login = lazy(() => import('@/pages/Login'))

function ProtectedLayout() {
  const navigate = useNavigate()
  const [ready, setReady] = useState(false)
  useEffect(() => {
    fetch('/api/auth/status').then(r => r.json()).then(s => {
      const tok = getToken()
      if (s.has_password && (!tok || isTokenExpired(tok))) {
        if (tok) clearToken()
        const cur = window.location.pathname + window.location.search
        navigate(isSafeReturnPath(cur) ? '/login?returnTo=' + encodeURIComponent(cur) : '/login', { replace: true })
      }
      else setReady(true)
    }).catch(() => setReady(true))
  }, [navigate])
  return ready ? <AppContent /> : <div className="app-loading"><Brand /><Spin size="large" /></div>
}

function AppContent() {
  const [themeMode, setThemeMode] = useState(getThemeMode)
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [platforms, setPlatforms] = useState<{ key: string; label: string }[]>([])
  const [hasPassword, setHasPassword] = useState(false)
  const location = useLocation()
  const navigate = useNavigate()
  useEffect(() => { applyThemeVars(themeMode); localStorage.setItem('theme', themeMode) }, [themeMode])
  useEffect(() => {
    fetch('/api/auth/status').then(r => r.json()).then(s => setHasPassword(s.has_password)).catch(() => {})
    apiFetch('/platforms').then((d: {name:string;display_name:string}[]) => setPlatforms((d || []).map(p => ({key:p.name,label:p.display_name})))).catch(() => {})
  }, [])
  useEffect(() => { setMobileOpen(false); window.scrollTo(0, 0) }, [location.pathname])
  const groups = [
    { label: '工作空间', items: [
      { path: '/', label: '总览', icon: <AppstoreOutlined /> },
      { path: '/register', label: '创建任务', icon: <PlusOutlined /> },
      { path: '/running-tasks', label: '运行任务', icon: <PlayCircleOutlined /> },
      { path: '/history', label: '任务历史', icon: <HistoryOutlined /> },
    ] },
    { label: '账号与服务', items: [
      { path: '/accounts', label: '账号管理', icon: <UserOutlined /> },
      { path: '/local-totp', label: '2FA 本地', icon: <SafetyCertificateOutlined /> },
      { path: '/mailboxes', label: '注册邮箱池', icon: <MailOutlined /> },
      ...platforms.map(p => ({path:p.key === 'icloud' ? '/icloud' : `/accounts/${p.key}`,label:p.label,icon:p.key === 'icloud' ? <CloudOutlined /> : <span className="platform-glyph">{p.label.charAt(0)}</span>})),
      { path: '/payments', label: '支付中心', icon: <CreditCardOutlined /> },
    ] },
    { label: '基础设置', items: [
      { path: '/proxies', label: '代理网络', icon: <GlobalOutlined /> },
      { path: '/settings', label: '全局配置', icon: <SettingOutlined /> },
    ] },
  ]
  const current = groups.flatMap(g => g.items).find(n => n.path === location.pathname)
  const sidebar = (compact: boolean) => <>
    <button className="brand-link" onClick={() => navigate('/')} aria-label="返回总览"><Brand compact={compact} /></button>
    <div className="nav-workspace"><span className="workspace-avatar">B</span>{!compact && <div>默认工作空间<small>管理员控制台</small></div>}</div>
    <nav className="nav-groups" aria-label="主导航">{groups.map(g => <div className="nav-group" key={g.label}><div className="nav-label">{compact ? '·' : g.label}</div>{g.items.map(n => <Tooltip title={compact ? n.label : ''} placement="right" key={n.path}><button className={'nav-item ' + (location.pathname === n.path ? 'is-active' : '')} onClick={() => navigate(n.path)} aria-label={n.label} aria-current={location.pathname === n.path ? 'page' : undefined}><span className="nav-icon">{n.icon}</span>{!compact && <span>{n.label}</span>}{!compact && location.pathname === n.path && <span className="nav-active-dot" />}</button></Tooltip>)}</div>)}</nav>
    <div className="sidebar-footer"><div className="sidebar-user"><span className="user-avatar">A</span>{!compact && <div>Administrator<small>工作空间管理员</small></div>}</div>{hasPassword && <Tooltip title="退出登录"><button className="logout-button" aria-label="退出登录" onClick={() => { clearToken(); navigate('/login') }}><LogoutOutlined /></button></Tooltip>}</div>
  </>
  return <ConfigProvider theme={themeMode === 'light' ? lightTheme : darkTheme} locale={zhCN}><AntdApp>
    <div className={'workspace-shell ' + (collapsed ? 'sidebar-collapsed' : '')}>
      <aside className="desktop-sidebar">{sidebar(collapsed)}</aside>
      <Drawer open={mobileOpen} onClose={() => setMobileOpen(false)} placement="left" width={258} className="navigation-drawer" title="导航" styles={{body:{padding:0,background:'#111d32'},header:{background:'#111d32',color:'#fff'}}}>{sidebar(false)}</Drawer>
      <div className="workspace-main">
        <div className="workspace-topbar"><div className="topbar-leading"><Button type="text" icon={<MenuOutlined />} className="mobile-nav-button" aria-label="打开导航" onClick={() => setMobileOpen(true)} /><Button type="text" className="desktop-collapse-button" aria-label={collapsed ? '展开导航' : '收起导航'} icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />} onClick={() => setCollapsed(!collapsed)} /><span className="breadcrumb-root">工作空间</span><RightOutlined className="breadcrumb-separator" /><span>{current?.label || '工作台'}</span></div><div className="topbar-actions"><span className="console-label">BAI CONSOLE</span><Tooltip title={themeMode === 'light' ? '切换深色模式' : '切换浅色模式'}><Button type="text" aria-label="切换主题" icon={themeMode === 'light' ? <MoonOutlined /> : <SunOutlined />} onClick={() => setThemeMode(themeMode === 'light' ? 'dark' : 'light')} /></Tooltip><span className="topbar-divider" /><span className="topbar-avatar">A</span></div></div>
        <main className={'workspace-content route-' + (location.pathname.split('/')[1] || 'dashboard')}><div className="page-content" key={location.pathname}>
          <Suspense fallback={<div className="page-loading"><Spin /></div>}><Routes><Route path="/" element={<Dashboard />} /><Route path="/accounts" element={<Accounts />} /><Route path="/local-totp" element={<LocalTotpPage />} /><Route path="/accounts/:platform" element={<Accounts />} /><Route path="/register" element={<RegisterTaskPage />} /><Route path="/icloud" element={<ICloudPage />} /><Route path="/mailboxes" element={<MailboxPool />} /><Route path="/running-tasks" element={<RunningTasks />} /><Route path="/payments" element={<Payments />} /><Route path="/history" element={<TaskHistory />} /><Route path="/proxies" element={<Proxies />} /><Route path="/settings" element={<Settings />} /></Routes></Suspense>
        </div><footer className="workspace-footer"><span>BAI · 账号管理工作空间</span><span>更清晰的流程，更专注的操作。</span></footer></main>
      </div>
    </div>
  </AntdApp></ConfigProvider>
}
export default function App() { return <BrowserRouter><Suspense fallback={<div className="app-loading"><Spin /></div>}><Routes><Route path="/login" element={<Login />} /><Route path="/*" element={<ProtectedLayout />} /></Routes></Suspense></BrowserRouter> }
