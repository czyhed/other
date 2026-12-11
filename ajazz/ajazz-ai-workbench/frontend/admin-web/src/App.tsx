import { LoginPage } from './pages/LoginPage';
import { AdminShell } from './shell/AdminShell';
import { useAdminSession } from './useAdminSession';

export default function App() {
  const auth = useAdminSession();
  if (auth.session.kind !== 'ready') return <LoginPage auth={auth} onLogin={auth.login} />;
  return <AdminShell session={auth.session} expire={auth.expire} logout={auth.logout} notice={auth.notice} />;
}
