import { CheckCircle2, CircleAlert, Clock3, LoaderCircle } from 'lucide-react'; import type { EvidenceStatus, ProcessingStatus } from '../../types/api'; import { titleCase } from '../../lib/formatters';
export function StatusBadge({ status }: { status: string }) { const icon = status === 'completed' || status === 'approved' || status === 'reviewed' || status === 'extracted' ? <CheckCircle2 size={13}/> : status === 'failed' || status === 'conflicting' ? <CircleAlert size={13}/> : status === 'processing' || status === 'ai_interpreted' ? <LoaderCircle className="spin" size={13}/> : <Clock3 size={13}/>; return <span className={`status-badge status-${status}`} aria-label={`Status: ${titleCase(status)}`}>{icon}{titleCase(status)}</span>; }
export const ProcessingBadge = ({ status }: { status: ProcessingStatus }) => <StatusBadge status={status}/>;
export const EvidenceBadge = ({ status }: { status: EvidenceStatus }) => <StatusBadge status={status}/>;

