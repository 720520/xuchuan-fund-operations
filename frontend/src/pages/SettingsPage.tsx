import { Plus, ShieldCheck } from "lucide-react";

import { number, timestamp, type Mailbox, type Member } from "../api";
import { roles } from "../forms";
import { ReceiptSettings, type ReceiptPolicy } from "../receipt-settings";
import { Empty, ErrorNote, PageTitle, Status } from "../components/workspace-primitives";
import { Button } from "../components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";

type SettingsPageProps = {
  isAdmin: boolean;
  managerId: string;
  managerName: string;
  members: Member[];
  membersError?: string;
  receipt?: ReceiptPolicy;
  receiptError?: string;
  maxNavChange?: string | null;
  mailboxes: Mailbox[];
  onDone: () => void;
  onCreateMember: () => void;
  onEditMember: (member: Member) => void;
  onConfigureRules: () => void;
  onCreateMailbox: () => void;
  onEditMailbox: (mailbox: Mailbox) => void;
  onTestMailbox: (mailbox: Mailbox) => void;
  onToggleMailbox: (mailbox: Mailbox) => void;
};

export function SettingsPage({
  isAdmin,
  managerId,
  managerName,
  members,
  membersError,
  receipt,
  receiptError,
  maxNavChange,
  mailboxes,
  onDone,
  onCreateMember,
  onEditMember,
  onConfigureRules,
  onCreateMailbox,
  onEditMailbox,
  onTestMailbox,
  onToggleMailbox,
}: SettingsPageProps) {
  return (
    <>
      <PageTitle
        eyebrow="THE RIGHT ACCESS, IN THE RIGHT PLACE"
        title="组织与权限"
        text="按牌照授权；一个账号可以属于多个牌照。"
      >
        {isAdmin && (
          <Button onClick={onCreateMember}>
            <Plus />
            创建成员
          </Button>
        )}
      </PageTitle>
      <ErrorNote error={membersError} />
      <ErrorNote error={receiptError} />
      {isAdmin && receipt && (
        <ReceiptSettings
          key={managerId + String(receipt.enabled) + receipt.followup_time}
          managerId={managerId}
          policy={receipt}
          done={onDone}
        />
      )}
      <section className="panel">
        <div className="panel-head">
          <h2>成员与角色</h2>
          <span className="muted">{managerName}</span>
        </div>
        <Table>
          <TableHeader>
            <TableRow>
              {["成员", "角色", "下载权限", "操作"].map((label) => (
                <TableHead key={label}>{label}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {members.map((member) => (
              <TableRow key={member.user_id}>
                <TableCell>
                  <strong>{member.name}</strong>
                  <small className="block-sub">{member.email}</small>
                </TableCell>
                <TableCell>
                  {member.roles.map((role) => roles[role] || role).join("、") || "已移除本牌照授权"}
                </TableCell>
                <TableCell>{member.can_download ? "已授权" : "未授权"}</TableCell>
                <TableCell>
                  <Button variant="ghost" onClick={() => onEditMember(member)}>
                    调整授权
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>
      <section className="panel panel-spaced">
        <div className="panel-head">
          <div>
            <h2>净值校验规则</h2>
            <p>单位净值为正、日期及币种等硬性规则始终启用。</p>
            <p>
              相邻有效估值日变化阈值：
              {maxNavChange
                ? number(Number(maxNavChange) * 100, 2) + "%"
                : "未启用，等待管理员配置"}
            </p>
          </div>
          <Button variant="outline" onClick={onConfigureRules}>
            配置异常阈值
          </Button>
        </div>
      </section>
      <section className="panel panel-spaced">
        <div className="panel-head">
          <div>
            <h2>邮箱接入</h2>
            <p>管理员可管理多个邮箱；授权码加密保存且永不回显。</p>
          </div>
          <Button variant="outline" onClick={onCreateMailbox}>
            <Plus />
            登记邮箱
          </Button>
        </div>
        {mailboxes.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                {["邮箱", "同步范围", "最近同步", "状态", "操作"].map((label) => (
                  <TableHead key={label}>{label}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {mailboxes.map((mailbox) => (
                <TableRow key={mailbox.id}>
                  <TableCell>
                    {mailbox.label}
                    <small className="block-sub">{mailbox.username || "待完善账号"}</small>
                    <small className="block-sub">
                      {mailbox.host
                        ? `${mailbox.host}:${mailbox.port} · ${mailbox.tls.toUpperCase()}`
                        : "旧版服务器配置"}
                    </small>
                  </TableCell>
                  <TableCell>
                    {mailbox.all_folders ? "所有文件夹" : "仅收件箱"}
                    <small className="block-sub">自 {mailbox.since}</small>
                  </TableCell>
                  <TableCell>{timestamp(mailbox.last_sync)}</TableCell>
                  <TableCell>
                    <Status
                      state={mailbox.error ? "review" : mailbox.enabled ? "completed" : "open"}
                      text={mailbox.error ? "同步异常" : mailbox.enabled ? "已启用" : "已停用"}
                    />
                    {mailbox.error && <small className="block-sub">{mailbox.error}</small>}
                  </TableCell>
                  <TableCell>
                    <div className="table-actions">
                      <Button variant="ghost" onClick={() => onEditMailbox(mailbox)}>
                        编辑
                      </Button>
                      {mailbox.credential_configured && (
                        <Button variant="ghost" onClick={() => onTestMailbox(mailbox)}>
                          测试连接
                        </Button>
                      )}
                      <Button variant="ghost" onClick={() => onToggleMailbox(mailbox)}>
                        {mailbox.enabled ? "停用" : "启用"}
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Empty
            title="未登记邮箱"
            text="点击“登记邮箱”，填写服务器和客户端授权码；测试成功后开始只读同步。"
          />
        )}
      </section>
      <div className="callout">
        <ShieldCheck size={19} />
        <div>
          <strong>管理权限，不等于业务操作权限。</strong>
          <p>
            创建产品、上传和日常补录需运营权限；异常由当前牌照成员共享处理。管理员拥有本牌照全部页面与操作权限；跨牌照关联和密码重置由部署工具完成。
          </p>
        </div>
      </div>
    </>
  );
}
