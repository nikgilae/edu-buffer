import React from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, createRoutesFromElements, Navigate, Outlet, Route, RouterProvider } from "react-router-dom";
import { AuthProvider, LoginPage, RequireAuth } from "./features/auth/Auth";
import { Layout } from "./shared/Layout";
import { HelpPage, HomePage } from "./features/home/Home";
import { ModulesPage, ModulePage } from "./features/modules/Modules";
import { SchedulePage, DirectLessonPage } from "./features/schedule/Schedule";
import { AccessPage } from "./features/access/Access";
import { JournalPage } from "./features/edu/Journal";
import { AttendancePage, LessonMovePage, RequestsPage, ReceivedPage, ReceivedVersionPage } from "./features/work/WorkPages";
import { MaterialsPage, MaterialsIndex, GradebookPage, ReceivedMaterialsPage, ReceivedMaterialPage } from "./features/materials/Materials";
import { TransferIndex, TransferPage } from "./features/transfer/Transfer";
import "./styles.css";

const router = createBrowserRouter(createRoutesFromElements(
  <Route element={<AuthProvider><Outlet /></AuthProvider>}>
    <Route path="/login" element={<LoginPage />} />
    <Route element={<RequireAuth><Layout /></RequireAuth>}>
      <Route index element={<HomePage />} />
      <Route path="/schedule" element={<SchedulePage />} />
      <Route path="/lessons/:id" element={<DirectLessonPage />} />
      <Route path="/lessons/:id/journal" element={<JournalPage />} />
      <Route path="/lessons/:id/attendance" element={<AttendancePage />} />
      <Route path="/lessons/:id/move" element={<LessonMovePage />} />
      <Route path="/requests" element={<RequestsPage />} />
      <Route path="/received" element={<RequireAuth responsible><ReceivedPage /></RequireAuth>} />
      <Route path="/received/:id" element={<RequireAuth responsible><ReceivedVersionPage /></RequireAuth>} />
      <Route path="/modules" element={<ModulesPage />} />
      <Route path="/modules/:id" element={<ModulePage />} />
      <Route path="/documents" element={<MaterialsIndex />} />
      <Route path="/modules/:id/materials/:section" element={<MaterialsPage />} />
      <Route path="/grades/:id/:group" element={<GradebookPage />} />
      <Route path="/received-materials" element={<RequireAuth responsible><ReceivedMaterialsPage /></RequireAuth>} />
      <Route path="/received-materials/:id" element={<RequireAuth responsible><ReceivedMaterialPage /></RequireAuth>} />
      <Route path="/help" element={<HelpPage />} />
      <Route path="/transfer" element={<RequireAuth responsible><TransferIndex /></RequireAuth>} />
      <Route path="/transfer/:id" element={<RequireAuth responsible><TransferPage /></RequireAuth>} />
      <Route path="/access" element={<RequireAuth responsible><AccessPage /></RequireAuth>} />
    </Route>
    <Route path="*" element={<Navigate to="/" replace />} />
  </Route>,
));

createRoot(document.getElementById("root")).render(<RouterProvider router={router} />);
