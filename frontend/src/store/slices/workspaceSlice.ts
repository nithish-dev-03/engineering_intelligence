import { createSlice, type PayloadAction } from '@reduxjs/toolkit';
interface WorkspaceState { projectId: string | null; memberId: string | null; }
const saved = localStorage.getItem('ei-project-id'); const initialState: WorkspaceState = { projectId: saved, memberId: null };
const workspaceSlice = createSlice({ name: 'workspace', initialState, reducers: { setProject: (state, action: PayloadAction<string | null>) => { state.projectId = action.payload; if (action.payload) localStorage.setItem('ei-project-id', action.payload); else localStorage.removeItem('ei-project-id'); }, setMember: (state, action: PayloadAction<string | null>) => { state.memberId = action.payload; } } });
export const { setProject, setMember } = workspaceSlice.actions; export default workspaceSlice.reducer;

