import type { ReactNode } from "react";
import { Layers3 } from "lucide-react";

import { stageLabel } from "../api";

export function Status({ state, text }: { state?: string; text?: string }) {
  return (
    <span
      className={
        "status " +
        (state === "review" || state === "open" || state === "liquidating"
          ? "amber"
          : state === "reversal" || state === "liquidated" || state === "archived"
            ? "clay"
            : "")
      }
    >
      <i />
      {text || stageLabel(state || "")}
    </span>
  );
}

export function Empty({
  title,
  text,
  children,
}: {
  title: string;
  text: string;
  children?: ReactNode;
}) {
  return (
    <div className="live-empty">
      <Layers3 size={30} />
      <h2>{title}</h2>
      <p>{text}</p>
      {children}
    </div>
  );
}

export function PageTitle({
  eyebrow,
  title,
  text,
  children,
}: {
  eyebrow: string;
  title: string;
  text: string;
  children?: ReactNode;
}) {
  return (
    <div className="page-heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{text}</p>
      </div>
      <div className="heading-buttons">{children}</div>
    </div>
  );
}

export function ErrorNote({ error }: { error?: string }) {
  return error ? <p role="alert" className="form-error">{error}</p> : null;
}
