import { createSlice, type PayloadAction } from '@reduxjs/toolkit';
interface UiState { sidebarOpen: boolean; darkMode: boolean; }
const initialState: UiState = { sidebarOpen: true, darkMode: false };
const uiSlice = createSlice({ name: 'ui', initialState, reducers: { toggleSidebar: (state) => { state.sidebarOpen = !state.sidebarOpen; }, setSidebar: (state, action: PayloadAction<boolean>) => { state.sidebarOpen = action.payload; }, toggleTheme: (state) => { state.darkMode = !state.darkMode; } } });
export const { toggleSidebar, setSidebar, toggleTheme } = uiSlice.actions; export default uiSlice.reducer;

