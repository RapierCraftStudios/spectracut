// SPDX-License-Identifier: AGPL-3.0-or-later
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import "./theme.css";
import { ApprovalsRoute } from "./routes/approvals";
import { ProjectsRoute } from "./routes/projects";
import { ProjectSettingsRoute } from "./routes/project-settings";
import { PrompterRoute } from "./routes/prompter";
import { ScriptEditorRoute } from "./routes/script-editor";
import { VoiceCheckRoute } from "./routes/voice-check";

const root = document.getElementById("root");
if (!root) throw new Error("#root element missing");

createRoot(root).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<ProjectsRoute />} />
        <Route path="/projects/:id/script" element={<ScriptEditorRoute />} />
        <Route path="/prompter/:id" element={<PrompterRoute />} />
        <Route path="/settings" element={<ProjectSettingsRoute />} />
        <Route path="/approvals" element={<ApprovalsRoute />} />
        <Route path="/voice-check" element={<VoiceCheckRoute />} />
      </Routes>
    </BrowserRouter>
  </StrictMode>,
);
