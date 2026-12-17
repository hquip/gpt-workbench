import type { ReactNode } from 'react'
import { ArrowRightOutlined, AppstoreOutlined } from '@ant-design/icons'
import { Button } from 'antd'

export function Brand({ compact = false }: { compact?: boolean }) {
  return <div className="brand"><span className="brand-mark">b<span>.</span></span>{!compact && <span className="brand-word">BAI<span>ACCOUNT CONSOLE</span></span>}</div>
}

export function PageHeader({ eyebrow, title, description, actions }: { eyebrow?: string; title: string; description?: ReactNode; actions?: ReactNode }) {
  return <header className="page-heading"><div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h1>{title}</h1>{description && <p>{description}</p>}</div>{actions && <div className="page-actions">{actions}</div>}</header>
}

export function EmptyState({ title, description, action, onAction, icon }: { title: string; description: string; action?: string; onAction?: () => void; icon?: ReactNode }) {
  return <div className="empty-state"><div className="empty-state-icon">{icon || <AppstoreOutlined />}</div><h3>{title}</h3><p>{description}</p>{action && <Button type="primary" onClick={onAction}>{action}<ArrowRightOutlined /></Button>}</div>
}
