import { Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from '../components/layout/AppShell';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { ProjectsPage } from '../features/projects/ProjectsPage';
import { ProjectOverviewPage } from '../features/projects/ProjectOverviewPage';
import { DocumentsPage } from '../features/documents/DocumentsPage';
import { MembersPage } from '../features/members/MembersPage';
import { AssistantPage } from '../features/assistant/AssistantPage';
import { ProcessingPage } from '../features/processing/ProcessingPage';
import { SettingsPage } from '../features/settings/SettingsPage';

export function App() {
  return <AppShell><Routes>
    <Route path="/" element={<DashboardPage />} />
    <Route path="/projects" element={<ProjectsPage />} />
    <Route path="/projects/:projectId" element={<ProjectOverviewPage />} />
    <Route path="/projects/:projectId/documents" element={<DocumentsPage />} />
    <Route path="/projects/:projectId/members" element={<MembersPage />} />
    <Route path="/projects/:projectId/assistant" element={<AssistantPage />} />
    <Route path="/documents" element={<ProjectsPage />} />
    <Route path="/processing" element={<ProcessingPage />} />
    <Route path="/settings" element={<SettingsPage />} />
    <Route path="*" element={<Navigate to="/" replace />} />
  </Routes></AppShell>;
}
