"use client";

import React, { useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export function BranchNameDialog({
  resolve,
  dismiss,
  initialName,
  action,
  allowEmpty = false,
}: ModalComponentProps<string> & {
  initialName: string;
  action: string;
  allowEmpty?: boolean;
}) {
  const [name, setName] = useState(initialName);
  const canSubmit = allowEmpty || Boolean(name.trim());

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSubmit) return;
        resolve(name.trim());
      }}
    >
      <label className="block space-y-2.5">
        <span className="text-sm font-medium text-foreground">分支名称</span>
        <Input
          autoFocus
          required={!allowEmpty}
          maxLength={80}
          placeholder={allowEmpty ? "输入分支名称（留空自动生成）" : "输入分支名称"}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={dismiss}>
          取消
        </Button>
        <Button type="submit" disabled={!canSubmit}>
          {action}
        </Button>
      </div>
    </form>
  );
}
