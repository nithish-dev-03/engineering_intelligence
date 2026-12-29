import { baseApi } from './baseApi';
export const healthApi = baseApi.injectEndpoints({ endpoints: (build) => ({ health: build.query<{ status: string; service?: string }, void>({ query: () => '/health', providesTags: ['Health'] }) }) });
export const { useHealthQuery } = healthApi;

