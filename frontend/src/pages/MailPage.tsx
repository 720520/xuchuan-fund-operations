import type { ReactNode } from "react";
import { Upload } from "lucide-react";

import { type MailItem, type Mailbox } from "../api";
import { MailWorkspace } from "../mail-workspace";
import { MailRoutingPanel } from "../components/mail-routing-panel";
import { ErrorNote, PageTitle } from "../components/workspace-primitives";
import { Button } from "../components/ui/button";
import { MailIntakePanel } from "../components/mail-intake-panel";

type MailPageProps = {
  managerId: string;
  base: string;
  mailboxes: Mailbox[];
  mailboxesError?: string;
  documentsError?: string;
  revision: number;
  canWrite: boolean;
  canManageShares: boolean;
  canReviewIntake: boolean;
  onOpenProduct: (id: string) => void;
  onOpenResults: () => void;
  onOpenExceptions: () => void;
  target: { itemId: string; request: number } | null;
  renderDetail: (item: MailItem) => ReactNode;
  onUpload: () => void;
  onAction: (item: MailItem) => void;
  onClassify: (item: MailItem) => void;
  onShareEvent: (item: MailItem) => void;
  onPositionSnapshot: (item: MailItem) => void;
  onChanged: () => void;
  onOpenMail: (mailItemId: string) => void;
};

export function MailPage({
  managerId,
  base,
  mailboxes,
  mailboxesError,
  documentsError,
  revision,
  canWrite,
  canManageShares,
  canReviewIntake,
  onOpenProduct,
  onOpenResults,
  onOpenExceptions,
  target,
  renderDetail,
  onUpload,
  onAction,
  onClassify,
  onShareEvent,
  onPositionSnapshot,
  onChanged,
  onOpenMail,
}: MailPageProps) {
  return (
    <>
      <PageTitle
        eyebrow="THE ORIGINAL, ALWAYS"
        title="邮件中心"
        text="邮件与附件统一留存。分类直接保存，需要跟进时再添加待办。"
      >
        {canWrite && (
          <Button onClick={onUpload}>
            <Upload />
            上传资料
          </Button>
        )}
      </PageTitle>
      <ErrorNote error={documentsError} />
      {canReviewIntake && <MailIntakePanel key={managerId} managerId={managerId} revision={revision}
        canWrite={canWrite && canManageShares} onChanged={onChanged} onOpenProduct={onOpenProduct}
        onOpenResults={onOpenResults} onOpenExceptions={onOpenExceptions} />}
      <MailWorkspace
        key={managerId}
        base={base}
        boxes={mailboxes}
        boxesError={mailboxesError}
        revision={revision}
        canWrite={canWrite}
        canManageShares={canManageShares}
        target={target}
        renderDetail={renderDetail}
        onAction={onAction}
        onClassify={onClassify}
        onShareEvent={onShareEvent}
        onPositionSnapshot={onPositionSnapshot}
        onChanged={onChanged}
      />
      {canManageShares && <MailRoutingPanel key={managerId}
        base={base}
        revision={revision}
        canWrite={canManageShares}
        onChanged={onChanged}
        onOpenMail={onOpenMail}
      />}
    </>
  );
}
