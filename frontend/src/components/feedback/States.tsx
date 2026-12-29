import { AlertTriangle, Inbox, LoaderCircle } from 'lucide-react';
export function LoadingState({ label = 'Loading workspace…' }: { label?: string }) { return <div className="state"><LoaderCircle className="spin" size={22}/><span>{label}</span></div>; }
export function EmptyState({ title, detail, icon = <Inbox size={22}/> }: { title: string; detail: string; icon?: React.ReactNode }) { return <div className="state empty-state"><div className="empty-icon">{icon}</div><strong>{title}</strong><span>{detail}</span></div>; }
export function ErrorState({ message = 'The backend could not complete this request.' }: { message?: string }) { return <div className="state error-state"><AlertTriangle size={21}/><span>{message}</span></div>; }

