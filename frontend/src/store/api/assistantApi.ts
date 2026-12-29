import { baseApi } from './baseApi'; import type { AssistantResponse } from '../../types/api';
export const assistantApi = baseApi.injectEndpoints({ endpoints: (build) => ({ assistantChat: build.mutation<AssistantResponse, { projectId: string; message: string }>({ query: ({ projectId, message }) => ({ url: `/projects/${projectId}/assistant/chat`, method: 'POST', body: { message } }) }) }) });
export const { useAssistantChatMutation } = assistantApi;

