import { configureStore } from '@reduxjs/toolkit'; import ui from './slices/uiSlice'; import workspace from './slices/workspaceSlice'; import { baseApi } from './api/baseApi';
export const store = configureStore({ reducer: { ui, workspace, [baseApi.reducerPath]: baseApi.reducer }, middleware: (getDefault) => getDefault().concat(baseApi.middleware) });
export type RootState = ReturnType<typeof store.getState>; export type AppDispatch = typeof store.dispatch;

