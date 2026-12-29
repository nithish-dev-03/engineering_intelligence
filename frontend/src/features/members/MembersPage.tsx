import { useEffect, useMemo, useState } from 'react';
import { Braces, Search } from 'lucide-react';
import { useParams } from 'react-router-dom';
import { PageHeader } from '../../components/shared/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '../../components/feedback/States';
import { EvidenceBadge } from '../../components/shared/StatusBadge';
import { useGetMemberEvidenceQuery, useGetMembersQuery, useRebuildMembersMutation } from '../../store/api/memberApi';
import { setMember } from '../../store/slices/workspaceSlice';
import { useAppDispatch, useAppSelector } from '../../hooks/redux';
import { titleCase } from '../../lib/formatters';

export function MembersPage() {
  const { projectId = '' } = useParams();
  const dispatch = useAppDispatch();
  const selected = useAppSelector((state) => state.workspace.memberId);
  const { data: members = [], isLoading, isError } = useGetMembersQuery(projectId);
  const [rebuildMembers] = useRebuildMembersMutation();
  const [search, setSearch] = useState('');
  const [type, setType] = useState('all');
  useEffect(() => { if (projectId) rebuildMembers(projectId); }, [projectId, rebuildMembers]);
  const filtered = useMemo(() => members.filter((member) => `${member.member_id} ${member.member_type}`.toLowerCase().includes(search.toLowerCase()) && (type === 'all' || member.member_type === type)), [members, search, type]);
  const member = members.find((item) => item.member_id === selected);

  return <>
    <PageHeader eyebrow="PROJECT / ENGINEERING DATA" title="Structural members" description="Explore extracted member records without hiding missing or conflicting information." />
    <div className="toolbar"><div className="search-input"><Search size={16} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search member IDs" /></div><select value={type} onChange={(event) => setType(event.target.value)}><option value="all">All types</option>{Array.from(new Set(members.map((item) => item.member_type))).map((item) => <option value={item} key={item}>{titleCase(item)}</option>)}</select></div>
    {isLoading ? <LoadingState label="Loading structural members…" /> : isError ? <ErrorState message="Member data could not be loaded." /> : filtered.length === 0 ? <EmptyState title="No extracted members" detail="Members appear here after document evidence has been normalized. If processing just completed, refresh this page." icon={<Braces size={22} />} /> : <div className="members-layout"><section className="panel table-wrap"><table><thead><tr><th>Member ID</th><th>Type</th><th>Attributes</th><th>Status</th></tr></thead><tbody>{filtered.map((item) => <tr className={selected === item.member_id ? 'selected-row' : ''} key={item.id} onClick={() => dispatch(setMember(item.member_id))}><td><strong>{item.member_id}</strong></td><td>{titleCase(item.member_type)}</td><td>{Object.keys(item.attributes || {}).length} available</td><td><EvidenceBadge status={item.status as never} /></td></tr>)}</tbody></table></section><MemberDetail projectId={projectId} member={member} /></div>}
  </>;
}

function MemberDetail({ projectId, member }: { projectId: string; member?: { member_id: string; member_type: string; attributes: Record<string, unknown>; status: string } }) {
  const { data: evidence = [], isLoading } = useGetMemberEvidenceQuery({ projectId, memberId: member?.member_id || '' }, { skip: !member });
  if (!member) return <section className="panel detail-panel"><EmptyState title="Select a member" detail="Choose a row to inspect attributes and source evidence." /></section>;
  return <section className="panel detail-panel"><div className="panel-head"><div><div className="eyebrow">MEMBER DETAIL</div><h2>{member.member_id}</h2><p className="muted">{titleCase(member.member_type)} · {member.status}</p></div></div><div className="attribute-grid">{Object.entries(member.attributes || {}).length ? Object.entries(member.attributes).map(([key, value]) => <div className="attribute" key={key}><span>{titleCase(key.replaceAll('_', ' '))}</span><strong>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</strong></div>) : <div className="missing">Not available in extracted evidence.</div>}</div><div className="json-section"><h3>Complete structured member data</h3><pre className="member-json">{JSON.stringify({ member_type: member.member_id, ...member.attributes }, null, 2)}</pre></div><div className="evidence-section"><h3>Source evidence</h3>{isLoading ? <LoadingState label="Loading evidence…" /> : evidence.length ? evidence.map((item) => <div className="evidence-card" key={item.id}><div className="evidence-head"><EvidenceBadge status={item.status} /><span>{item.source_type} · {item.extraction_method}</span></div><p>{item.original_text}</p><small>{JSON.stringify(item.location)}</small></div>) : <div className="missing">No source evidence is available for this member.</div>}</div></section>;
}
