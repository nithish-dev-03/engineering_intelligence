import { baseApi } from './baseApi'; import type { Document, DocumentStatus } from '../../types/api';
export const documentApi = baseApi.injectEndpoints({ endpoints: (build) => ({
  getDocuments: build.query<Document[], string>({ query: (projectId) => `/projects/${projectId}/documents`, providesTags: (result) => result ? [...result.map((d) => ({ type: 'Documents' as const, id: d.id })), 'Documents'] : ['Documents'] }),
  uploadDocument: build.mutation<Document, { projectId: string; file: File }>({ query: ({ projectId, file }) => { const form = new FormData(); form.append('file', file); return { url: `/projects/${projectId}/documents`, method: 'POST', body: form }; }, invalidatesTags: ['Documents', 'Projects'] }),
  getDocumentStatus: build.query<DocumentStatus, string>({ query: (id) => `/documents/${id}/status`, providesTags: (_r, _e, id) => [{ type: 'Documents', id }] }),
  retryDocument: build.mutation<Document, string>({ query: (id) => ({ url: `/documents/${id}/retry`, method: 'POST' }), invalidatesTags: ['Documents'] }),
  deleteDocument: build.mutation<void, string>({ query: (id) => ({ url: `/documents/${id}`, method: 'DELETE' }), invalidatesTags: ['Documents', 'Projects'] }),
}) });
export const { useGetDocumentsQuery, useUploadDocumentMutation, useGetDocumentStatusQuery, useRetryDocumentMutation, useDeleteDocumentMutation } = documentApi;

