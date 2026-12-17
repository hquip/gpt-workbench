import { useEffect, useState } from 'react'
import { Alert, Button, Card, Progress, Skeleton, Tag } from 'antd'
import { ArrowRightOutlined, CheckCircleOutlined, ClockCircleOutlined, GlobalOutlined, PlusOutlined, ReloadOutlined, SettingOutlined, UserOutlined, PlayCircleOutlined, CloseCircleOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { getPlatformLabel } from '@/lib/platforms'
import { apiFetch } from '@/lib/utils'
import { EmptyState, PageHeader } from '@/components/Workspace'

interface Stats { total: number; by_status: Record<string, number>; by_platform: Record<string, number> }
interface RecentTask { id: string; platform: string; status: string; total: number; success: number; created_at: string | number }
const statusLabels: Record<string,string> = { registered:'已注册',trial:'试用中',subscribed:'已订阅',expired:'已过期',invalid:'已失效',running:'运行中',pending:'等待中',done:'已完成',failed:'失败',stopped:'已停止' }
const taskColors: Record<string,string> = { running:'processing',pending:'default',done:'success',failed:'error',stopped:'warning' }

export default function Dashboard() {
  const navigate = useNavigate()
  const [stats, setStats] = useState<Stats | null>(null)
  const [tasks, setTasks] = useState<RecentTask[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const load = async () => {
    setLoading(true); setError('')
    const results = await Promise.allSettled([apiFetch('/accounts/stats'),apiFetch('/tasks')])
    if (results[0].status === 'fulfilled') setStats(results[0].value)
    else setError('账号统计暂时无法加载，请稍后刷新。')
    if (results[1].status === 'fulfilled') setTasks(Array.isArray(results[1].value) ? [...results[1].value].reverse().slice(0,4) : [])
    else setError(e => e || '任务记录暂时无法加载，请稍后刷新。')
    setLoading(false)
  }
  useEffect(() => { void load() }, [])
  const metrics = [
    {label:'全部账号',value:stats?.total,icon:<UserOutlined />,tone:'blue',note:'当前工作空间'},
    {label:'试用中',value:stats?.by_status?.trial ?? (stats ? 0 : undefined),icon:<ClockCircleOutlined />,tone:'amber',note:'账号状态统计'},
    {label:'已订阅',value:stats?.by_status?.subscribed ?? (stats ? 0 : undefined),icon:<CheckCircleOutlined />,tone:'green',note:'账号状态统计'},
    {label:'需要关注',value:stats ? (stats.by_status?.expired || 0) + (stats.by_status?.invalid || 0) : undefined,icon:<CloseCircleOutlined />,tone:'rose',note:'已过期或已失效'},
  ]
  return <div className="dashboard-page">
    <PageHeader eyebrow="OVERVIEW" title="工作空间总览" description="账号、任务与服务状态，一处掌握。" actions={<Button icon={<ReloadOutlined spin={loading} />} loading={loading} onClick={load}>刷新数据</Button>} />
    <section className="overview-hero"><div><div className="hero-kicker"><span />YOUR WORKSPACE, SIMPLIFIED</div><h2>从这里，开始有序管理。</h2><p>创建任务、管理账号、追踪每一步进度。<br />把复杂的流程，留给工作空间。</p><div className="hero-buttons"><Button type="primary" size="large" icon={<PlusOutlined />} onClick={() => navigate('/register')}>创建任务</Button><Button size="large" onClick={() => navigate('/accounts')}>查看账号<ArrowRightOutlined /></Button></div></div><div className="hero-visual" aria-hidden="true"><div className="orbit orbit-one" /><div className="orbit orbit-two" /><div className="visual-core"><span>b.</span></div><span className="orbit-node node-one"><UserOutlined /></span><span className="orbit-node node-two"><GlobalOutlined /></span><span className="orbit-node node-three"><PlayCircleOutlined /></span></div></section>
    {error && <Alert type="warning" showIcon message={error} />}
    <div className="metric-grid">{metrics.map(m => <Card key={m.label} className="metric-card"><div className="metric-top"><span>{m.label}</span><span className={'metric-icon tone-' + m.tone}>{m.icon}</span></div><div className="metric-value">{loading && !stats ? <Skeleton.Input active size="small" /> : (m.value ?? '—')}</div><div className="metric-note"><span className={'small-dot tone-' + m.tone} />{m.note}</div></Card>)}</div>
    <div className="dashboard-grid"><Card title="最近任务" extra={<Button type="link" onClick={() => navigate('/running-tasks')}>查看全部<ArrowRightOutlined /></Button>} className="recent-tasks-card">{loading && !tasks.length ? <Skeleton active /> : tasks.length ? <div className="recent-task-list">{tasks.map(t => <div className="recent-task" key={t.id}><span className="task-list-icon"><PlayCircleOutlined /></span><div className="recent-task-name"><strong>{getPlatformLabel(t.platform)}</strong><small>{t.id.slice(0,16)}</small></div><Tag color={taskColors[t.status]}>{statusLabels[t.status] || t.status}</Tag><span className="task-list-count">{t.success || 0} / {t.total || 0}</span></div>)}</div> : <EmptyState title="还没有任务记录" description="创建第一个任务，进度和结果会显示在这里。" action="创建任务" onAction={() => navigate('/register')} icon={<PlayCircleOutlined />} />}</Card>
    <Card title="快速入口" className="quick-links-card">{[{icon:<UserOutlined />,title:'账号管理',desc:'导入、筛选与管理账号',path:'/accounts'},{icon:<GlobalOutlined />,title:'代理网络',desc:'维护连接与地区配置',path:'/proxies'},{icon:<SettingOutlined />,title:'全局配置',desc:'邮箱、集成与安全设置',path:'/settings'}].map(q => <button key={q.path} className="quick-link" onClick={() => navigate(q.path)}><span className="quick-link-icon">{q.icon}</span><span><strong>{q.title}</strong><small>{q.desc}</small></span><ArrowRightOutlined /></button>)}</Card></div>
    <div className="dashboard-grid distribution-grid"><Card title="平台分布" extra={<span className="section-meta">ACCOUNTS BY PLATFORM</span>}>{stats?.total ? Object.entries(stats.by_platform || {}).map(([p,n]) => <div className="distribution-row" key={p}><div><strong>{getPlatformLabel(p)}</strong><span>{n} 个账号</span></div><Progress percent={Math.round(n / stats.total * 100)} showInfo={false} strokeColor="var(--accent)" /></div>) : <div className="quiet-empty">添加账号后，查看各平台的账号分布。</div>}</Card><Card title="账号状态" extra={<span className="section-meta">ACCOUNT STATUS</span>}>{stats?.total ? Object.entries(stats.by_status || {}).map(([s,n]) => <div className="status-distribution" key={s}><span><i className={'small-dot tone-' + (s === 'invalid' ? 'rose' : s === 'expired' ? 'amber' : 'blue')} />{statusLabels[s] || s}</span><strong>{n}</strong></div>) : <div className="quiet-empty">添加账号后，查看订阅与有效性状态。</div>}</Card></div>
  </div>
}
