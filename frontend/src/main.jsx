import React from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, Navigate, RouterProvider } from 'react-router-dom';
import '@fontsource-variable/geist';
import '@fontsource-variable/geist-mono';
import './styles.css';
import Shell from './components/Shell';
import { ToastProvider } from './components/ui';
import { ConfirmProvider, MotionProvider } from './components/Motion';
import { AuthProvider } from './lib/auth';
import Login from './pages/Login';
import Landing from './pages/Landing';
import Dashboard from './pages/Dashboard';
import Ponds from './pages/Ponds';
import Pond from './pages/Pond';
import NewRound from './pages/NewRound';
import Round from './pages/Round';
import History from './pages/History';
import Evaluation from './pages/Evaluation';
import Settings from './pages/Settings';
import ContentPage from './pages/ContentPage';
import Profile from './pages/Profile';
import NotFound from './pages/NotFound';

const router = createBrowserRouter([
  { path: '/welcome', element: <Landing /> },
  { path: '/login', element: <Login /> },
  {
    path: '/',
    element: <Shell />,
    children: [
      { index: true, element: <Dashboard /> },
      { path: 'ponds', element: <Ponds /> },
      { path: 'ponds/:pondId', element: <Pond /> },
      { path: 'sample', element: <NewRound /> },
      { path: 'rounds/:roundId', element: <Round /> },
      { path: 'history', element: <History /> },
      { path: 'review', element: <Navigate to="/" replace /> },
      { path: 'evaluation', element: <Evaluation /> },
      { path: 'settings', element: <Settings /> },
      { path: 'maintenance', element: <Navigate to="/settings" replace /> },
      { path: 'faqs', element: <ContentPage contentKey="faqs" /> },
      { path: 'about', element: <ContentPage contentKey="about" /> },
      { path: 'profile', element: <Profile /> },
      { path: '*', element: <NotFound /> },
    ],
  },
]);

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <MotionProvider>
      <AuthProvider>
        <ToastProvider>
          <ConfirmProvider>
            <RouterProvider router={router} />
          </ConfirmProvider>
        </ToastProvider>
      </AuthProvider>
    </MotionProvider>
  </React.StrictMode>,
);
