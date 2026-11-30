import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App.jsx";
import { AuthProvider, useAuth } from "./context/AuthContext.jsx";
import AuthPage from "./pages/AuthPage";
import PollPausedBar from "./components/PollPausedBar.jsx";
import { StudentClassPage, TeacherClassPage } from "./pages/ClassroomPages.jsx";
import "./styles/theme.css";

// Two classroom addresses sit outside the normal app (Firebase Hosting and Vite both
// serve index.html for any path, so these load the same bundle):
//   /class/<code>  — students; no account needed
//   /teach/<code>  — the teacher's console; needs the normal login
const path = window.location.pathname;
const studentCode = path.match(/^\/class\/([\w-]+)\/?$/)?.[1];
const teacherCode = path.match(/^\/teach\/([\w-]+)\/?$/)?.[1];

function TeacherGate({ code }) {
  const { user, booting } = useAuth();
  if (booting) return <div className="spinner" style={{ padding: 40 }}>Loading…</div>;
  if (!user) return <AuthPage />;
  return <TeacherClassPage code={code} />;
}

let root;
if (studentCode) {
  root = <StudentClassPage code={studentCode} />;
} else if (teacherCode) {
  root = (
    <AuthProvider>
      <TeacherGate code={teacherCode} />
    </AuthProvider>
  );
} else {
  root = (
    <AuthProvider>
      <App />
    </AuthProvider>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {root}
    <PollPausedBar />
  </React.StrictMode>
);
