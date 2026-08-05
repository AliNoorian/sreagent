import React from "react";
import ReactDOM from "react-dom/client";

import SREAgentConsole from "./SREAgentConsole.jsx";
import "./main.css";

const root = document.getElementById("root");

ReactDOM.createRoot(root).render(
  <React.StrictMode>
    <SREAgentConsole />
  </React.StrictMode>,
);
