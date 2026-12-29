import { baseApi } from './baseApi'; import type { Project } from '../../types/api';
export const projectApi = baseApi.injectEndpoints({ endpoints: (build) => ({
  getProjects: build.query<Project[], void>({ query: () => '/projects', providesTags: ['Projects'] }),
  getProject: build.query<Project, string>({ query: (id) => `/projects/${id}`, providesTags: (_r, _e, id) => [{ type: 'Projects', id }] }),
  createProject: build.mutation<Project, { name: string; description?: string }>({ query: (body) => ({ url: '/projects', method: 'POST', body }), invalidatesTags: ['Projects'] }),
  updateProject: build.mutation<Project, { id: string; name?: string; description?: string }>({ query: ({ id, ...body }) => ({ url: `/projects/${id}`, method: 'PATCH', body }), invalidatesTags: ['Projects'] }),
  deleteProject: build.mutation<void, string>({ query: (id) => ({ url: `/projects/${id}`, method: 'DELETE' }), invalidatesTags: ['Projects'] }),
}) });
export const { useGetProjectsQuery, useGetProjectQuery, useCreateProjectMutation, useUpdateProjectMutation, useDeleteProjectMutation } = projectApi;

