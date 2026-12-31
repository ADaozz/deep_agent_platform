"use client";

import React, { useRef, useState } from "react";
import { File, Pencil, Plus, Upload, X } from "lucide-react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { SelectMenu } from "@/components/ui/select-menu";
import { uploadLibraryFile, type AuthSession, type WorkflowDSL, type WorkflowInputSpec, type WorkflowIOContract } from "@/lib/api";
import { fieldClass, FormActions, iconButton, Section, smallButton, useWorkflowReadOnly } from "./WorkflowFields";
import { WorkflowFieldBatchModal, type BatchInputResult } from "./WorkflowFieldBatchModal";

type FieldType = NonNullable<WorkflowInputSpec["type"]>;
export type Inputs = NonNullable<WorkflowDSL["inputs"]>;
const types:Record<FieldType,string>={string:"文本",number:"数字",boolean:"布尔值",date_range:"日期范围",file:"文件",json:"对象",array:"列表"};

export function serializeFieldValue(value: unknown) {
  if (value == null) return "";
  return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}
const serialize = serializeFieldValue;

export function parseFieldValue(raw:string,spec:WorkflowInputSpec):unknown{
  if (!raw.trim()) return undefined;
  switch(spec.type) {
    case "number":{
      if(!Number.isFinite(Number(raw))) throw new Error("请输入有效数字");
      return Number(raw);
    }
    case "boolean":
      if (!["true","false"].includes(raw)) throw new Error("请选择是或否");
      return raw==="true";
    case "json":
      try {return JSON.parse(raw);}catch{throw new Error("请输入有效的 JSON");}
    case "array":
      if (raw.trim().startsWith("[")) {
        try {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) return parsed;
        } catch {
          throw new Error("请输入有效的 JSON 数组或逗号分隔列表");
        }
      }
      return raw.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
    default:return raw;
  }
}

export function ValueField({session,spec,value,label,onChange,multiline=false}:{
  session:AuthSession;spec:WorkflowInputSpec;value:string;label:string;onChange:(value:string)=>void;multiline?:boolean;
}){
  const modal=useModalHost();
  const [filename,setFilename]=useState("");
  const [uploading,setUploading]=useState(false);
  const uploadInputRef=useRef<HTMLInputElement|null>(null);
  const common={className:fieldClass,"aria-label":label,value,onChange:(e:React.ChangeEvent<HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement>)=>onChange(e.target.value)};
  if(spec.type==="boolean") return (
    <SelectMenu
      ariaLabel={label}
      value={value}
      onChange={onChange}
      options={[
        { value: "", label: "未设置" },
        { value: "true", label: "是" },
        { value: "false", label: "否" },
      ]}
      className="h-8 w-full rounded-lg border-border bg-background px-2.5 text-xs font-normal shadow-none dark:border-border dark:bg-background"
    />
  );
  if(spec.type==="json"|| (multiline&&spec.type==="string"))return <textarea {...common} rows={3} className={fieldClass+(spec.type==="json"?" font-mono":"")} />;
  if(spec.type==="file") return <div className="flex items-center gap-1">
    <button type="button" aria-label={label} className={fieldClass+" flex min-w-0 flex-1 items-center gap-2 text-left"} onClick={async()=>{
      const files=await modal.open(LibraryPickerModal,{session});
      if(files?.length){setFilename(files[0].filename);onChange(files[0].file_id)}
    }}><File className="size-3.5 shrink-0"/><span className="truncate">{uploading ? "正在上传…" : (filename || value || "从资料库选择文件")}</span></button>
    <input ref={uploadInputRef} type="file" accept=".xlsx,.xlsm,.csv,.pdf,.docx,.pptx,.md,.txt,.json" className="hidden" onChange={async(e)=>{
      const f=e.target.files?.[0];
      e.target.value="";
      if(!f) return;
      setUploading(true);
      try{
        const stored=await uploadLibraryFile(session,f);
        setFilename(stored.filename);
        onChange(stored.file_id);
      }finally{setUploading(false);}
    }}/>
    <button type="button" className={iconButton} title="上传本地文件" aria-label="上传本地文件" disabled={uploading} onClick={()=>uploadInputRef.current?.click()}><Upload className="size-3.5"/></button>
    {value&&<button type="button" className={iconButton} aria-label="移除文件" onClick={()=>{setFilename("");onChange("")}}><X className="size-3.5"/></button>}
  </div>;
  return <input {...common} type={spec.type==="number"?"number":"text"} step="any" placeholder={spec.type==="date_range"?"例如，本周":undefined}/>;
}

type FieldEntry=[string,WorkflowInputSpec];
function InputDefinition({session,initial,names,review,resolve,dismiss}:{
  session:AuthSession;initial?:FieldEntry;names:string[];review:boolean;
}&ModalComponentProps<FieldEntry>){
  const [name,setName]=useState(initial?.[0]??"");
  const [type,setType]=useState<FieldType>(initial?.[1].type??"string");
  const [required,setRequired]=useState(initial?.[1].required??false);
  const [description,setDescription]=useState(initial?.[1].description??"");
  const [raw,setRaw]=useState(serialize(initial?.[1].default));
  const [error,setError]=useState("");
  return <form className="space-y-4 text-xs" onSubmit={event=>{
    event.preventDefault();
    const id=name.trim();
    if(id!==initial?.[0]&&(!/^[a-zA-Z][a-zA-Z0-9_]{0,63}$/.test(id)||["constructor","prototype"].includes(id)))return setError("用字母开头，可包含数字和下划线，最多 64 个字符");
    if(id!==initial?.[0] && names.includes(id))return setError("变量名已存在");
    try{
      const value=raw===serialize(initial?.[1].default)&&initial?.[1].type===type?initial?.[1].default:parseFieldValue(raw,{type});
      resolve([id,{type,required,description:description.trim(),default:value??null}]);
    }catch(err){setError((err as Error).message)}
  }}>
    <h3 className="text-sm font-semibold">{initial?"编辑":"添加"}{review?"确认字段":"输入变量"}</h3>
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(6rem,0.55fr)] gap-2">
      <label className="space-y-1">变量名<input autoFocus required readOnly={!!initial} placeholder={review?"content":"topic"} className={fieldClass+" read-only:bg-muted"} value={name} onChange={e=>setName(e.target.value)}/></label>
      <div className="space-y-1">
        <span className="block">类型</span>
        <SelectMenu
          ariaLabel="字段类型"
          value={type}
          onChange={(v) => {
            setType(v as FieldType);
            setRaw("");
          }}
          options={Object.entries(types).map(([key, text]) => ({ value: key, label: text }))}
          className="h-8 w-full rounded-lg border-border bg-background px-2.5 text-xs font-normal shadow-none dark:border-border dark:bg-background"
        />
      </div>
    </div>
    <label className="block space-y-1">{review?"字段名称":"描述"}<input className={fieldClass} maxLength={300} value={description} onChange={e=>setDescription(e.target.value)} placeholder={review?"例如，修改后的正文":"例如，周报的主题"}/></label>
    <Section title="默认值"><ValueField key={type} session={session} spec={{type}} value={raw} label="默认值" onChange={setRaw}/></Section>
    <label className="inline-flex items-center gap-2"><input type="checkbox" checked={required} onChange={e=>setRequired(e.target.checked)}/>必填</label>
    {review&&name==="content"&&<p className="text-muted-foreground">填写的正文将作为确认后的输出。</p>}
    {error&&<p role="alert" className="text-destructive">{error}</p>}
    <FormActions dismiss={dismiss}/>
  </form>;
}

export function InputDefinitions({
  session,
  fields,
  inputContract,
  onChange,
  onBatchChange,
  review = false,
}: {
  session: AuthSession;
  fields: Inputs;
  inputContract?: WorkflowIOContract;
  onChange: (next: Inputs) => void;
  onBatchChange?: (nextInputs: Inputs, nextContract: WorkflowIOContract) => void;
  review?: boolean;
}) {
  const readOnly = useWorkflowReadOnly();
  const modal = useModalHost();
  const editSingle = async (initial?: FieldEntry) => {
    if (readOnly) return;
    const next = await modal.open(InputDefinition, { session, names: Object.keys(fields), initial, review });
    if (next) onChange({ ...fields, [next[0]]: next[1] });
  };
  const openBatch = async () => {
    if (readOnly) return;
    const res = (await modal.open(
      WorkflowFieldBatchModal,
      {
        mode: "input" as const,
        initialInputs: fields,
        initialInputContract: inputContract,
      },
      { wide: true },
    )) as BatchInputResult | null;
    if (!res) return;
    if (onBatchChange) {
      onBatchChange(res.inputs, res.inputContract);
    } else {
      onChange(res.inputs);
    }
  };

  if (!review) {
    const contractFmt = (inputContract?.format ?? "json").toUpperCase();
    const entries = Object.entries(fields);
    const typeTag = (t?: FieldType) => {
      switch (t) {
        case "number":
          return "Number";
        case "boolean":
          return "Boolean";
        case "file":
          return "File";
        case "array":
          return "Array";
        case "json":
          return "Object";
        case "date_range":
          return "DateRange";
        default:
          return "String";
      }
    };
    return (
      <div className="space-y-2" data-testid="input-business-contract-section">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold text-foreground">输入字段</span>
            {contractFmt === "XML" && (
              <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                XML
              </span>
            )}
          </div>
          {!readOnly && (
            <button
              type="button"
              data-testid="input-batch-config-btn"
              aria-label="配置输入字段"
              title="添加或批量配置输入字段与请求协议"
              className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              onClick={() => void openBatch()}
            >
              <Plus className="size-4" />
            </button>
          )}
        </div>

        {entries.length === 0 ? (
          readOnly ? (
            <div className="rounded-lg border border-dashed border-border/75 px-3 py-2.5 text-center text-[11.5px] text-muted-foreground">
              未配置输入字段
            </div>
          ) : (
            <button
              type="button"
              onClick={() => void openBatch()}
              className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-dashed border-border/80 px-3 py-2.5 text-[11.5px] text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground"
            >
              <Plus className="size-3.5" />
              <span>添加输入字段</span>
            </button>
          )
        ) : (
          <div className="space-y-1.5">
            {entries.map(([name, spec]) => (
              <div
                key={name}
                onClick={readOnly ? undefined : () => void openBatch()}
                className={`group flex items-center justify-between gap-2 rounded-lg border border-border/75 bg-muted/30 px-2.5 py-2 dark:bg-white/[0.03] ${
                  readOnly
                    ? "cursor-default"
                    : "cursor-pointer transition-colors hover:border-border hover:bg-muted/55 dark:hover:bg-white/[0.06]"
                }`}
              >
                <div className="flex min-w-0 flex-1 items-center gap-1.5">
                  <span className="shrink-0 font-mono text-[11px] font-semibold text-blue-500">
                    {"{x}"}
                  </span>
                  <span className="truncate font-mono text-[12px] font-medium text-foreground">
                    {name}
                  </span>
                  {spec.description && (
                    <span className="truncate text-[11.5px] text-muted-foreground">
                      · {spec.description}
                    </span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2 text-[11px] text-muted-foreground">
                  {spec.required && (
                    <span className="text-[11px] text-muted-foreground/90">必填</span>
                  )}
                  <span className="font-mono text-[10.5px] text-muted-foreground/80">
                    {typeTag(spec.type)}
                  </span>
                  {!readOnly && (
                    <button
                      type="button"
                      className="hidden size-5 cursor-pointer items-center justify-center rounded text-muted-foreground hover:bg-destructive/10 hover:text-destructive group-hover:inline-flex"
                      aria-label={"删除 " + name}
                      onClick={(e) => {
                        e.stopPropagation();
                        onChange(
                          Object.fromEntries(Object.entries(fields).filter(([key]) => key !== name)),
                        );
                      }}
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  return <Section title="确认时填写" actions={
    readOnly ? undefined : <button type="button" className={smallButton} onClick={()=>void editSingle()}><Plus className="size-3.5"/>添加字段</button>
  }>
    {Object.entries(fields).map(([name,spec])=><div key={name} className="flex items-center rounded-lg border border-border/70 px-2 py-1">
      {readOnly ? (
        <div className="flex min-w-0 flex-1 items-center gap-1 py-1.5 text-left">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1"><span className="truncate font-medium">{name}</span>{spec.required&&<span className="text-destructive">*</span>}
              <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">{types[spec.type??"string"]}</span>
            </div>
            {spec.description&&<div className="mt-0.5 truncate text-muted-foreground">{spec.description}</div>}
          </div>
        </div>
      ) : (
        <button type="button" onClick={()=>void editSingle([name,spec])} aria-label={"编辑 "+name} className="group flex min-w-0 flex-1 items-center gap-1 py-1.5 text-left">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1"><span className="truncate font-medium">{name}</span>{spec.required&&<span className="text-destructive">*</span>}
              <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">{types[spec.type??"string"]}</span>
            </div>
            {spec.description&&<div className="mt-0.5 truncate text-muted-foreground">{spec.description}</div>}
          </div>
          <Pencil className="size-3 shrink-0 opacity-0 group-hover:opacity-100"/>
        </button>
      )}
      {!readOnly && <button type="button" className={iconButton} aria-label={"删除 "+name} onClick={()=>onChange(Object.fromEntries(Object.entries(fields).filter(([key])=>key!==name)))}><X className="size-3.5"/></button>}
    </div>)}
  </Section>;
}

export function reviewInputs(fields: Record<string,unknown>[]=[]):Inputs {
  return Object.fromEntries(fields.map((f,i)=>{
    const key=String(f.key??f.name??f.id??"field_"+(i+1));
    const type=String(f.type??"string");
    const safeType=(Object.hasOwn(types,type)?type:"string") as WorkflowInputSpec["type"];
    return [key, {type:safeType,description:String(f.label??f.description??key),required:!!f.required,default:f.default}];
  }));
}
export function reviewFields(fields: Inputs, original:Record<string,unknown>[]=[]){
  return Object.entries(fields).map(([key,spec])=>{
    const prev=original.find((f,i)=>String(f.key??f.name??f.id??"field_"+(i+1))===key);
    return {...prev,key,label:spec.description||key,type:spec.type,required:spec.required,default:spec.default};
  });
}

export function WorkflowValuesModal({session,title,action,fields,resolve,dismiss,allowMissing=false}:{
  session:AuthSession;title:string;action:string;fields:Inputs;allowMissing?:boolean
}&ModalComponentProps<Record<string,unknown>>){
  const [draft,setDraft]=useState<Record<string,string>>({});
  const [errors,setErrors]=useState<Record<string,string>>({});
  return <form className="space-y-4 text-xs" onSubmit={event=>{
    event.preventDefault();
    const messages:Record<string,string>={};
    const values:Record<string,unknown>={};
    for(const [name,spec] of Object.entries(fields)){
      try{
        const value=Object.hasOwn(draft,name)?parseFieldValue(draft[name],spec):spec.default;
        if(value!=null && !(typeof value==="string"&&!value.trim()))values[name]=value;
        else if(spec.required && !allowMissing)messages[name]="请填写此项";
      }catch(err){messages[name]=(err as Error).message}
    }
    setErrors(messages);
    if (!Object.keys(messages).length)resolve(values);
  }}>
    <h3 className="pr-6 text-base font-semibold">{title}</h3>
    {Object.entries(fields).map(([name,spec])=><Section key={name} title={(spec.description||name)+(spec.required&&!allowMissing?" *":"")}>
      <ValueField session={session} label={name} spec={spec} multiline value={Object.hasOwn(draft,name)?draft[name]:serialize(spec.default)}
        onChange={value=>setDraft(previous=>({...previous,[name]:value}))}/>
      {errors[name]&&<p className="text-destructive" role="alert">{errors[name]}</p>}
    </Section>)}
    <FormActions dismiss={dismiss} action={action}/>
  </form>;
}

export async function collectInputs(modal:ReturnType<typeof useModalHost>,session:AuthSession,dsl:WorkflowDSL,action:string){
  const fields=dsl.inputs??{};
  if(!Object.keys(fields).length)return {};
  return modal.open(WorkflowValuesModal,{session,title:action+" · 输入参数",action,fields,allowMissing:action==="试运行"});
}
