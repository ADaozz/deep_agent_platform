"use client";

import React, { useRef, useState } from "react";
import { File, Pencil, Plus, Upload, X } from "lucide-react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { uploadLibraryFile, type AuthSession, type WorkflowDSL, type WorkflowInputSpec } from "@/lib/api";
import { fieldClass, FormActions, iconButton, Section, smallButton } from "./WorkflowFields";

type FieldType = NonNullable<WorkflowInputSpec["type"]>;
export type Inputs = NonNullable<WorkflowDSL["inputs"]>;
const types:Record<FieldType,string>={string:"文本",number:"数字",boolean:"布尔值",date_range:"日期范围",file:"文件",json:"JSON"};

function serialize(value:unknown){
  if (value==null) return "";
  return typeof value==="object" ? JSON.stringify(value,null,2) : String(value);
}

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
    default:return raw;
  }
}

function ValueField({session,spec,value,label,onChange,multiline=false}:{
  session:AuthSession;spec:WorkflowInputSpec;value:string;label:string;onChange:(value:string)=>void;multiline?:boolean;
}){
  const modal=useModalHost();
  const [filename,setFilename]=useState("");
  const [uploading,setUploading]=useState(false);
  const uploadInputRef=useRef<HTMLInputElement|null>(null);
  const common={className:fieldClass,"aria-label":label,value,onChange:(e:React.ChangeEvent<HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement>)=>onChange(e.target.value)};
  if(spec.type==="boolean") return <select {...common}><option value="">未设置</option><option value="true">是</option><option value="false">否</option></select>;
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
      <label className="space-y-1">类型<select className={fieldClass} value={type} onChange={e=>{setType(e.target.value as FieldType);setRaw("")}}>
        {Object.entries(types).map(([key,text])=><option value={key} key={key}>{text}</option>)}
      </select></label>
    </div>
    <label className="block space-y-1">{review?"字段名称":"描述"}<input className={fieldClass} maxLength={300} value={description} onChange={e=>setDescription(e.target.value)} placeholder={review?"例如，修改后的正文":"例如，周报的主题"}/></label>
    <Section title="默认值"><ValueField key={type} session={session} spec={{type}} value={raw} label="默认值" onChange={setRaw}/></Section>
    <label className="inline-flex items-center gap-2"><input type="checkbox" checked={required} onChange={e=>setRequired(e.target.checked)}/>必填</label>
    {review&&name==="content"&&<p className="text-muted-foreground">填写的正文将作为确认后的输出。</p>}
    {error&&<p role="alert" className="text-destructive">{error}</p>}
    <FormActions dismiss={dismiss}/>
  </form>;
}

export function InputDefinitions({session,fields,onChange,review=false}:{
  session:AuthSession;fields:Inputs;onChange:(next:Inputs)=>void;review?:boolean
}){
  const modal=useModalHost();
  const edit=async (initial?:FieldEntry)=>{
    const next=await modal.open(InputDefinition,{session,names:Object.keys(fields),initial,review});
    if(next)onChange({...fields,[next[0]]:next[1]});
  };
  return <Section title={review?"确认时填写":"输入变量"} actions={
    <button type="button" className={smallButton} onClick={()=>void edit()}><Plus className="size-3.5"/>{review?"添加字段":"添加变量"}</button>
  }>
    {Object.entries(fields).map(([name,spec])=><div key={name} className="flex items-center rounded-lg border border-border/70 px-2 py-1">
      <button type="button" onClick={()=>void edit([name,spec])} aria-label={"编辑 "+name} className="group flex min-w-0 flex-1 items-center gap-1 py-1.5 text-left">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1"><span className="truncate font-medium">{name}</span>{spec.required&&<span className="text-destructive">*</span>}
            <span className="shrink-0 rounded bg-muted px-1 text-[10px] text-muted-foreground">{types[spec.type??"string"]}</span>
          </div>
          {spec.description&&<div className="mt-0.5 truncate text-muted-foreground">{spec.description}</div>}
        </div>
        <Pencil className="size-3 shrink-0 opacity-0 group-hover:opacity-100"/>
      </button>
      <button type="button" className={iconButton} aria-label={"删除 "+name} onClick={()=>onChange(Object.fromEntries(Object.entries(fields).filter(([key])=>key!==name)))}><X className="size-3.5"/></button>
    </div>)}
  </Section>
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
