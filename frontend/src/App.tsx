/*
 * App.tsx
 * Root router implementing the strict two-page AntBox workspace:
 *   - `/` renders the Recruitment Dashboard (overview, pipeline, shortlists, review, inbox, evals).
 *   - `/assistant` renders the AI Assistant powered by Onee and Groq voice.
 * Wraps the active route in a single keyed container so each page transition plays one
 * smooth GPU-composited blur and scale entrance without double-animating nested views.
 */
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { DashboardPage } from './pages/DashboardPage';
import { AssistantPage } from './pages/AssistantPage';

// Strict two-page architecture: `/` (Dashboard) and `/assistant` (AI Assistant).
function TwoPageRoutes() {
  const location = useLocation();
  return (
    <div key={location.pathname} className="animate-page-enter">
      <Routes location={location}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/assistant" element={<AssistantPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppShell>
        <TwoPageRoutes />
      </AppShell>
    </BrowserRouter>
  );
}

export default App;
