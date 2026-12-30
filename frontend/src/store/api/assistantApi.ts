import { baseApi } from './baseApi'; import type { AssistantResponse, OutputSchema, StructuralQueryResponse } from '../../types/api';
type SchemaPayload = { name: string; description?: string; schema_definition: Record<string, unknown> };
export const assistantApi = baseApi.injectEndpoints({ endpoints: (build) => ({
  assistantChat: build.mutation<AssistantResponse, { projectId: string; message: string }>({ query: ({ projectId, message }) => ({ url: `/projects/${projectId}/assistant/chat`, method: 'POST', body: { message } }) }),
  getSchemas: build.query<OutputSchema[], string>({ query: (projectId) => `/projects/${projectId}/schemas`, providesTags: ['Schemas'] }),
  createSchema: build.mutation<OutputSchema, { projectId: string; payload: SchemaPayload }>({ query: ({ projectId, payload }) => ({ url: `/projects/${projectId}/schemas`, method: 'POST', body: payload }), invalidatesTags: ['Schemas'] }),
  structuralQuery: build.mutation<StructuralQueryResponse, { projectId: string; message: string; schema_id?: string; schema_definition?: Record<string, unknown> }>({ query: ({ projectId, ...body }) => ({ url: `/projects/${projectId}/assistant/query`, method: 'POST', body }) }),
}) });
export const { useAssistantChatMutation, useGetSchemasQuery, useCreateSchemaMutation, useStructuralQueryMutation } = assistantApi;

