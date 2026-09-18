import type { ReactNode } from "react";
import { Upload } from "lucide-react";

import { type MailItem, type Mailbox } from "../api";
import { MailWorkspace } from "../mail-workspace";
import { ErrorNote, PageTitle } from "../components/workspace-primitives";
import { Button } from "../components/ui/button";

type MailPageProps = {
  managerId: string;
  base: string;
  mailboxes: Mailbox[];
  mailboxesError?: string;
  documentsError?: string;
  revision: number;
  canWrite: boolean;
  canManageShares: boolean;
  target: { itemId: string; request: number } | null;
  renderDetail: (item: MailItem) => ReactNode;
  onUpload: () => void;
  onAction: (item: MailItem) => void;
  onClassify: (item: MailItem) => void;
  onShareEvent: (item: MailItem) => void;
  onPositionSnapshot: (item: MailItem) => void;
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
  target,
  renderDetail,
  onUpload,
  onAction,
  onClassify,
  onShareEvent,
  onPositionSnapshot,
}: MailPageProps) {
  return (
    <>
      <PageTitle
        eyebrow="THE ORIGINAL, ALWAYS"
        title="邮件中心"
        text="默认聚焦需要处理的业务邮件；自动处理的数据邮件仍可通过搜索或全部邮件查找。"
      >
        {canWrite && (
          <Button onClick={onUpload}>
            <Upload />
            上传资料
          </Button>
        )}
      </PageTitle>
      <ErrorNote error={documentsError} />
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
      />
    </>
  );
}
