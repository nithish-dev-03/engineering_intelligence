import { baseApi } from './baseApi'; import type { Member, Evidence } from '../../types/api';
export const memberApi = baseApi.injectEndpoints({ endpoints: (build) => ({
  getMembers: build.query<Member[], string>({ query: (projectId) => `/projects/${projectId}/members`, providesTags: ['Members'] }),
  rebuildMembers: build.mutation<{ member_count: number }, string>({ query: (projectId) => ({ url: `/projects/${projectId}/members/rebuild`, method: 'POST' }), invalidatesTags: ['Members'] }),
  getMemberEvidence: build.query<Evidence[], { projectId: string; memberId: string }>({ query: ({ projectId, memberId }) => `/projects/${projectId}/members/${encodeURIComponent(memberId)}/evidence`, providesTags: ['Evidence'] }),
}) });
export const { useGetMembersQuery, useGetMemberEvidenceQuery, useRebuildMembersMutation } = memberApi;

