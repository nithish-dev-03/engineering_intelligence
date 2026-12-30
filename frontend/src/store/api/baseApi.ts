import { createApi, fetchBaseQuery } from '@reduxjs/toolkit/query/react';
import type { ApiError } from '../../types/api';
const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1';
export const baseApi = createApi({ reducerPath: 'api', baseQuery: fetchBaseQuery({ baseUrl }), tagTypes: ['Projects', 'Documents', 'Members', 'Evidence', 'Health', 'Schemas'], endpoints: () => ({}) });
export const errorMessage = (error: unknown) => { const typed = error as { data?: ApiError; error?: string }; return typed?.data?.detail || typed?.data?.message || typed?.error || 'The request could not be completed.'; };

