import { Link, useParams } from 'react-router-dom';
import { ArrowRight, Bot, Database, Layers3 } from 'lucide-react';
import { useGetProjectQuery } from '../../store/api/projectApi';
import { PageHeader } from '../../components/shared/PageHeader';
import { ErrorState, LoadingState } from '../../components/feedback/States';
import { formatDate } from '../../lib/formatters';

export function ProjectOverviewPage() {
  const { projectId = '' } = useParams(); const { data: project, isLoading, isError } = useGetProjectQuery(projectId);
  if (isLoading) return <LoadingState/>; if (isError || !project) return <ErrorState message="This project could not be loaded."/>;
  return <><PageHeader eyebrow="PROJECT WORKSPACE" title={project.name} description={project.description || 'No project description has been provided.'}/><div className="overview-band"><div><span>Documents</span><strong>{project.document_count}</strong></div><div><span>Created</span><strong>{formatDate(project.created_at)}</strong></div><div><span>Evidence posture</span><strong>Source-linked</strong></div></div><div className="workspace-links"><WorkspaceLink to={`/projects/${project.id}/documents`} icon={<Database size={20}/>} title="Document library" text="Upload and monitor PDF and Excel source files."/><WorkspaceLink to={`/projects/${project.id}/members`} icon={<Layers3 size={20}/>} title="Engineering data" text="Inspect extracted structural members and evidence."/><WorkspaceLink to={`/projects/${project.id}/assistant`} icon={<Bot size={20}/>} title="Engineering assistant" text="Ask source-grounded questions about this project."/></div></>;
}
function WorkspaceLink({ to, icon, title, text }: { to: string; icon: React.ReactNode; title: string; text: string }) { return <Link to={to} className="workspace-link"><span className="workspace-link-icon">{icon}</span><span><strong>{title}</strong><small>{text}</small></span><ArrowRight size={16}/></Link>; }
