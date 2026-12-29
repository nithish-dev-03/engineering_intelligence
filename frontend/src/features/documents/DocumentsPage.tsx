import { useRef, useState } from 'react';
import { AlertTriangle, FileText, RefreshCw, Trash2, UploadCloud } from 'lucide-react';
import { useParams } from 'react-router-dom';
import { PageHeader } from '../../components/shared/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '../../components/feedback/States';
import { ProcessingBadge } from '../../components/shared/StatusBadge';
import { useDeleteDocumentMutation, useGetDocumentsQuery, useRetryDocumentMutation, useUploadDocumentMutation } from '../../store/api/documentApi';
import { formatBytes, formatDate } from '../../lib/formatters';
import { errorMessage } from '../../store/api/baseApi';

const allowed = ['.pdf', '.xlsx', '.xlsm', '.dwg', '.dxf'];

export function DocumentsPage() {
  const { projectId = '' } = useParams();
  const input = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState('');
  const [upload, uploadState] = useUploadDocumentMutation();
  const [retry] = useRetryDocumentMutation();
  const [deleteDocument] = useDeleteDocumentMutation();
  const { data: docs = [], isLoading, isError, refetch } = useGetDocumentsQuery(projectId, { pollingInterval: 3000 });

  const addFiles = async (files: FileList | File[]) => {
    setMessage('');
    for (const file of Array.from(files)) {
      const ext = `.${file.name.split('.').pop()?.toLowerCase()}`;
      if (!allowed.includes(ext)) { setMessage(`${file.name}: unsupported file type`); continue; }
      try { await upload({ projectId, file }).unwrap(); } catch (error) { setMessage(`${file.name}: ${errorMessage(error)}`); }
    }
    refetch();
  };

  const removeDocument = async (id: string, filename: string) => {
    if (!window.confirm(`Delete ${filename}? This removes the uploaded file, revisions, jobs, and extracted evidence.`)) return;
    try { setMessage(''); await deleteDocument(id).unwrap(); } catch (error) { setMessage(`Could not delete ${filename}: ${errorMessage(error)}`); }
  };

  return <>
    <PageHeader eyebrow="PROJECT / DOCUMENTS" title="Document library" description="Upload and monitor PDF, Excel, DWG, and DXF source files." actions={<>
      <button className="button secondary" onClick={() => refetch()}><RefreshCw size={15} />Refresh</button>
      <button className="button primary" onClick={() => input.current?.click()}><UploadCloud size={15} />Upload files</button>
      <input ref={input} hidden type="file" multiple accept={allowed.join(',')} onChange={(event) => event.target.files && addFiles(event.target.files)} />
    </>} />
    {message && <div className="inline-error page-notice"><AlertTriangle size={16} />{message}</div>}
    {uploadState.isLoading && <div className="upload-progress"><UploadCloud size={16} />Uploading file… processing continues in the background.</div>}
    <div className="upload-drop" onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); addFiles(event.dataTransfer.files); }}><UploadCloud size={23} /><strong>Drop engineering documents here</strong><span>PDF, XLSX, XLSM, DWG, and DXF · max 500 MB per file</span></div>
    {isLoading ? <LoadingState label="Loading documents…" /> : isError ? <ErrorState message="Documents could not be loaded for this project." /> : docs.length === 0 ? <EmptyState title="No documents in this project" detail="Upload a source document to begin extraction." icon={<FileText size={22} />} /> :
      <div className="panel table-wrap"><table><thead><tr><th>Document</th><th>Type</th><th>Size</th><th>Revision</th><th>Status</th><th>Uploaded</th><th>Actions</th></tr></thead><tbody>{docs.map((doc) => <tr key={doc.id}>
        <td><div className="table-primary"><FileText size={16} /><span><strong>{doc.original_filename}</strong><small>{doc.content_hash.slice(0, 12)}…</small></span></div></td><td>{doc.extension.replace('.', '').toUpperCase()}</td><td>{formatBytes(doc.size_bytes)}</td><td>r{doc.current_revision}</td>
        <td><ProcessingBadge status={doc.status} />{doc.error_message && <small className="error-text">{doc.error_message}</small>}</td><td>{formatDate(doc.created_at)}</td><td><div className="row-actions">
          {doc.status === 'failed' && <button className="icon-button" title="Retry processing" aria-label={`Retry ${doc.original_filename}`} onClick={() => retry(doc.id)}><RefreshCw size={15} /></button>}
          <button className="icon-button danger-button" title="Delete document" aria-label={`Delete ${doc.original_filename}`} onClick={() => removeDocument(doc.id, doc.original_filename)}><Trash2 size={15} /></button>
        </div></td>
      </tr>)}</tbody></table></div>}
  </>;
}
