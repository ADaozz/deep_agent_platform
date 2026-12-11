"use client";

import { Eye, EyeOff, Loader2 } from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { InputOTP, InputOTPGroup, InputOTPSlot } from "@/components/ui/input-otp";
import {
  Questionnaire,
  QuestionnaireActions,
  QuestionnaireChoice,
  QuestionnaireChoiceDescription,
  QuestionnaireChoices,
  QuestionnaireError,
  QuestionnaireInput,
  QuestionnaireItem,
  QuestionnaireNext,
  QuestionnairePrevious,
  QuestionnaireProgress,
  QuestionnaireSubmit,
  QuestionnaireTitle,
} from "@/components/ui/questionnaire";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { HumanInputField, HumanInputPrompt } from "@/lib/api";
import { cn } from "@/lib/utils";

type Answer = string | string[] | boolean;
type Values = Record<string, Answer>;
type Secrets = Record<string, string>;

function defaultAnswer(field: HumanInputField): Answer {
  return field.type === "multi_select" ? [] : field.type === "boolean" ? false : "";
}

function isEmpty(answer: Answer | undefined): boolean {
  if (Array.isArray(answer)) return answer.length === 0;
  if (typeof answer === "boolean") return false;
  return !String(answer ?? "").trim();
}

function isOtpField(field: HumanInputField): boolean {
  if (field.type !== "text") return false;
  return /验证码|校验码|verification code|one[- ]time|otp/i.test(`${field.label} ${field.placeholder ?? ""}`);
}

function fieldHasChoices(field: HumanInputField): boolean {
  return (field.options?.length ?? 0) > 0;
}

function optionLabel(field: HumanInputField, value: string): string {
  return field.options?.find((option) => option.value === value)?.label ?? value;
}

function SecretInput({
  field,
  value,
  onChange,
  disabled,
}: {
  field: HumanInputField;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <InputGroup>
      <InputGroupInput
        id={field.id}
        type={visible ? "text" : "password"}
        autoComplete="new-password"
        placeholder={field.placeholder || "输入敏感信息"}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        aria-label={field.label}
      />
      <InputGroupAddon align="inline-end">
        <InputGroupButton
          type="button"
          size="icon-xs"
          aria-label={visible ? "隐藏内容" : "显示内容"}
          onClick={() => setVisible((current) => !current)}
          disabled={disabled}
        >
          {visible ? <EyeOff /> : <Eye />}
        </InputGroupButton>
      </InputGroupAddon>
    </InputGroup>
  );
}

function QuestionnaireFields({
  fields,
  answers,
  other,
  onAnswer,
  onOther,
  onSubmit,
  busy,
  error,
}: {
  fields: HumanInputField[];
  answers: Values;
  other: Record<string, string>;
  onAnswer: (id: string, answer: Answer) => void;
  onOther: (id: string, value: string) => void;
  onSubmit: () => void;
  busy: boolean;
  error?: string | null;
}) {
  const items = useMemo(
    () =>
      fields.map((field) => ({
        name: field.id,
        required: field.required,
        choices: (field.options ?? [])
          .filter((option) => !option.allowsCustomText)
          .map((option) => ({ value: option.value })),
      })),
    [fields],
  );

  return (
    <Questionnaire
      items={items}
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <QuestionnaireProgress />
      {fields.map((field) => {
        const answer = answers[field.id];
        const choices = (field.options ?? []).filter((option) => !option.allowsCustomText);
        const allowsOther = (field.options ?? []).some((option) => option.allowsCustomText);
        return (
          <QuestionnaireItem
            key={field.id}
            name={field.id}
            required={field.required}
            multiple={field.type === "multi_select"}
          >
            <QuestionnaireTitle>{field.label}</QuestionnaireTitle>
            {fieldHasChoices(field) ? (
              <QuestionnaireChoices>
                {choices.map((option) => {
                  const checked =
                    field.type === "multi_select"
                      ? Array.isArray(answer) && answer.includes(option.value)
                      : answer === option.value;
                  return (
                    <QuestionnaireChoice
                      key={option.value}
                      value={option.value}
                      checked={checked}
                      disabled={busy}
                      onChange={(event) => {
                        if (field.type === "multi_select") {
                          const current = Array.isArray(answer) ? answer : [];
                          onAnswer(
                            field.id,
                            event.target.checked
                              ? [...current, option.value]
                              : current.filter((value) => value !== option.value),
                          );
                        } else {
                          onAnswer(field.id, option.value);
                          onOther(field.id, "");
                        }
                      }}
                    >
                      <span className="font-medium">{option.label}</span>
                      {option.description ? (
                        <QuestionnaireChoiceDescription>{option.description}</QuestionnaireChoiceDescription>
                      ) : null}
                    </QuestionnaireChoice>
                  );
                })}
                {allowsOther && (
                  <QuestionnaireInput
                    aria-label={`${field.label}的自定义答案`}
                    placeholder="其他：输入自定义答案"
                    value={other[field.id] ?? ""}
                    disabled={busy}
                    onChange={(event) => {
                      onOther(field.id, event.target.value);
                      if (field.type !== "multi_select") onAnswer(field.id, event.target.value);
                    }}
                  />
                )}
              </QuestionnaireChoices>
            ) : (
              <QuestionnaireInput
                aria-label={field.label}
                placeholder={field.placeholder || "输入答案"}
                value={typeof answer === "string" ? answer : ""}
                disabled={busy}
                onChange={(event) => onAnswer(field.id, event.target.value)}
              />
            )}
            <QuestionnaireError />
          </QuestionnaireItem>
        );
      })}
      <QuestionnaireActions>
        <QuestionnairePrevious>上一步</QuestionnairePrevious>
        <QuestionnaireNext>下一步</QuestionnaireNext>
        <QuestionnaireSubmit disabled={busy}>
          {busy ? (
            <span className="inline-flex items-center gap-1.5">
              <Loader2 className="size-3.5 animate-spin" /> 提交中
            </span>
          ) : (
            "提交"
          )}
        </QuestionnaireSubmit>
      </QuestionnaireActions>
      {error && <FieldError>{error}</FieldError>}
    </Questionnaire>
  );
}

function FieldForm({
  fields,
  answers,
  other,
  secrets,
  error,
  busy,
  onAnswer,
  onOther,
  onSecret,
  onSubmit,
}: {
  fields: HumanInputField[];
  answers: Values;
  other: Record<string, string>;
  secrets: Secrets;
  error: string | null;
  busy: boolean;
  onAnswer: (id: string, answer: Answer) => void;
  onOther: (id: string, value: string) => void;
  onSecret: (id: string, value: string) => void;
  onSubmit: () => void;
}) {
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <FieldGroup>
        {fields.map((field) => {
          const answer = answers[field.id];
          const choices = (field.options ?? []).filter((option) => !option.allowsCustomText);
          const allowsOther = (field.options ?? []).some((option) => option.allowsCustomText);
          return (
            <Field key={field.id} data-invalid={field.required && isEmpty(answer) ? true : undefined}>
              <FieldLabel htmlFor={field.id}>{field.label}</FieldLabel>
              {field.type === "textarea" ? (
                <Textarea
                  id={field.id}
                  value={typeof answer === "string" ? answer : ""}
                  placeholder={field.placeholder || undefined}
                  disabled={busy}
                  onChange={(event) => onAnswer(field.id, event.target.value)}
                />
              ) : field.type === "secret" ? (
                <SecretInput
                  field={field}
                  value={secrets[field.id] ?? ""}
                  onChange={(value) => onSecret(field.id, value)}
                  disabled={busy}
                />
              ) : field.type === "boolean" ? (
                <div className="flex items-center gap-2">
                  <Switch
                    id={field.id}
                    checked={answer === true}
                    disabled={busy}
                    onCheckedChange={(checked) => onAnswer(field.id, checked)}
                  />
                  <span className="text-sm text-muted-foreground">{answer === true ? "是" : "否"}</span>
                </div>
              ) : field.type === "single_select" ? (
                <div className="flex flex-col gap-2">
                  <RadioGroup
                    value={typeof answer === "string" ? answer : ""}
                    onValueChange={(value) => {
                      onAnswer(field.id, value);
                      onOther(field.id, "");
                    }}
                    disabled={busy}
                  >
                    {choices.map((option) => (
                      <FieldLabel key={option.value} htmlFor={`${field.id}-${option.value}`} className="font-normal">
                        <RadioGroupItem id={`${field.id}-${option.value}`} value={option.value} />
                        <span className="flex flex-col gap-0.5">
                          <span>{option.label}</span>
                          {option.description && <FieldDescription>{option.description}</FieldDescription>}
                        </span>
                      </FieldLabel>
                    ))}
                  </RadioGroup>
                  {allowsOther && (
                    <Input
                      value={other[field.id] ?? ""}
                      placeholder="其他：输入自定义答案"
                      disabled={busy}
                      onChange={(event) => {
                        onOther(field.id, event.target.value);
                        onAnswer(field.id, event.target.value);
                      }}
                    />
                  )}
                </div>
              ) : field.type === "multi_select" ? (
                <div className="flex flex-col gap-2">
                  {choices.map((option) => {
                    const checked = Array.isArray(answer) && answer.includes(option.value);
                    return (
                      <FieldLabel key={option.value} htmlFor={`${field.id}-${option.value}`} className="font-normal">
                        <Checkbox
                          id={`${field.id}-${option.value}`}
                          checked={checked}
                          disabled={busy}
                          onCheckedChange={(next) => {
                            const current = Array.isArray(answer) ? answer : [];
                            onAnswer(
                              field.id,
                              next ? [...current, option.value] : current.filter((value) => value !== option.value),
                            );
                          }}
                        />
                        <span className="flex flex-col gap-0.5">
                          <span>{option.label}</span>
                          {option.description && <FieldDescription>{option.description}</FieldDescription>}
                        </span>
                      </FieldLabel>
                    );
                  })}
                  {allowsOther && (
                    <Input
                      value={other[field.id] ?? ""}
                      placeholder="其他：输入自定义答案"
                      disabled={busy}
                      onChange={(event) => onOther(field.id, event.target.value)}
                    />
                  )}
                </div>
              ) : isOtpField(field) ? (
                <InputOTP
                  id={field.id}
                  maxLength={6}
                  value={typeof answer === "string" ? answer : ""}
                  disabled={busy}
                  onChange={(value) => onAnswer(field.id, value)}
                >
                  <InputOTPGroup>
                    {Array.from({ length: 6 }, (_, index) => (
                      <InputOTPSlot key={index} index={index} />
                    ))}
                  </InputOTPGroup>
                </InputOTP>
              ) : (
                <Input
                  id={field.id}
                  value={typeof answer === "string" ? answer : ""}
                  placeholder={field.placeholder || undefined}
                  disabled={busy}
                  onChange={(event) => onAnswer(field.id, event.target.value)}
                />
              )}
              {field.type === "secret" && (
                <FieldDescription>{field.secret_name ? `保存为 ${field.secret_name}` : "敏感信息不会进入对话记录"}</FieldDescription>
              )}
              {field.required && isEmpty(answer) && field.type !== "secret" && <FieldError>此项为必填项</FieldError>}
            </Field>
          );
        })}
      </FieldGroup>
      {error && <FieldError>{error}</FieldError>}
      <div className="flex justify-end">
        <Button type="submit" size="sm" disabled={busy}>
          {busy && <Loader2 className="size-4 animate-spin" />}
          提交
        </Button>
      </div>
    </form>
  );
}

export function HumanInputInteraction({
  prompt,
  busy = false,
  error,
  onSubmit,
}: {
  prompt: HumanInputPrompt;
  busy?: boolean;
  error?: string | null;
  onSubmit: (values: Values, secrets: Secrets) => void;
}) {
  const fields = useMemo<HumanInputField[]>(
    () =>
      prompt.fields?.length
        ? prompt.fields
        : [{ id: "text", type: "textarea", label: "回复", required: true, options: [] }],
    [prompt.fields],
  );
  const [answers, setAnswers] = useState<Values>(() =>
    Object.fromEntries(fields.map((field) => [field.id, defaultAnswer(field)])),
  );
  const [other, setOther] = useState<Record<string, string>>({});
  const [secrets, setSecrets] = useState<Secrets>({});
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    setAnswers(Object.fromEntries(fields.map((field) => [field.id, defaultAnswer(field)])));
    setOther({});
    setSecrets({});
    setLocalError(null);
  }, [fields]);

  const title = prompt.title?.trim() ?? "";
  const question = prompt.question?.trim() ?? "";
  const showTitle = !!title && title !== question;
  const showQuestion = !!question;
  const reason = prompt.reason?.trim() ?? "";
  const showReason = !!reason && reason !== question && reason !== title;
  const useQuestionnaire = fields.every(
    (field) => field.type !== "textarea" && field.type !== "secret" && field.type !== "boolean" && !isOtpField(field),
  );

  const validate = (): boolean => {
    for (const field of fields) {
      if (!field.required) continue;
      if (field.type === "secret") {
        if (!(secrets[field.id] ?? "").trim()) {
          setLocalError("请填写必填的敏感信息");
          return false;
        }
        continue;
      }
      const answer = answers[field.id];
      if (isEmpty(answer) && !(other[field.id] ?? "").trim()) {
        setLocalError("请回答必填项");
        return false;
      }
    }
    setLocalError(null);
    return true;
  };

  const submit = () => {
    if (!validate()) return;
    const values: Values = {};
    const secretValues: Secrets = {};
    for (const field of fields) {
      if (field.type === "secret") {
        const value = (secrets[field.id] ?? "").trim();
        if (value) secretValues[field.id] = value;
        continue;
      }
      if (field.type === "multi_select") {
        const selected = Array.isArray(answers[field.id]) ? [...(answers[field.id] as string[])] : [];
        if ((other[field.id] ?? "").trim()) selected.push((other[field.id] ?? "").trim());
        values[field.id] = selected;
      } else if (fieldHasChoices(field) && (other[field.id] ?? "").trim()) {
        values[field.id] = (other[field.id] ?? "").trim();
      } else {
        values[field.id] = answers[field.id] ?? defaultAnswer(field);
      }
    }
    onSubmit(values, secretValues);
  };

  return (
    <section aria-label="需要补充信息" className="rounded-xl border border-border bg-card p-3 text-card-foreground">
      {(showTitle || showQuestion || showReason) && (
        <header className="mb-3 flex flex-col gap-1 px-0.5">
          {showTitle && <h3 className="text-sm font-medium">{title}</h3>}
          {showQuestion && <p className={cn("text-sm", showTitle ? "text-muted-foreground" : "font-medium")}>{question}</p>}
          {showReason && <p className="text-xs text-muted-foreground">{reason}</p>}
          {prompt.recommendation?.value && (
            <p className="text-xs text-muted-foreground">
              推荐：{optionLabel(fields[0], prompt.recommendation.value)}
              {prompt.recommendation.reason ? ` · ${prompt.recommendation.reason}` : ""}
            </p>
          )}
        </header>
      )}
      {useQuestionnaire ? (
        <QuestionnaireFields
          fields={fields}
          answers={answers}
          other={other}
          onAnswer={(id, answer) => setAnswers((current) => ({ ...current, [id]: answer }))}
          onOther={(id, value) => setOther((current) => ({ ...current, [id]: value }))}
          onSubmit={submit}
          busy={busy}
          error={error ?? localError}
        />
      ) : (
        <FieldForm
          fields={fields}
          answers={answers}
          other={other}
          secrets={secrets}
          error={error ?? localError}
          busy={busy}
          onAnswer={(id, answer) => setAnswers((current) => ({ ...current, [id]: answer }))}
          onOther={(id, value) => setOther((current) => ({ ...current, [id]: value }))}
          onSecret={(id, value) => setSecrets((current) => ({ ...current, [id]: value }))}
          onSubmit={submit}
        />
      )}
    </section>
  );
}
