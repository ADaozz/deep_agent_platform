"use client";

import React, { useRef, useState } from "react";
import { Braces, ChevronDown, Plus, Search, X } from "lucide-react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import type { WorkflowVariable } from "./workflowGraph";

export const fieldClass = "block min-w-0 w-full rounded-lg border border-border bg-background px-2.5 py-2 text-xs leading-5 text-foreground outline-none transition-colors placeholder:text-muted-foreground/70 focus:border-indigo-500/70 focus:ring-2 focus:ring-indigo-500/10 disabled:opacity-60";
export const smallButton = "inline-flex shrink-0 items-center justify-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40";
export const iconButton = "inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40";

export function FormActions({dismiss,action="确定",disabled=false}:{dismiss:()=>void;action?:string;disabled?:boolean}) {
  return <div className="flex items-center justify-end gap-2 pt-2">
    <button type="button" className={smallButton} onClick={dismiss}>取消</button>
    <button type="submit" disabled={disabled} className="rounded-lg bg-foreground px-4 py-2 text-xs font-medium text-background disabled:opacity-40">{action}</button>
  </div>;
}

export function Section({
  title,
  required = false,
  hint,
  error,
  children,
  actions,
}: {
  title: string;
  required?: boolean;
  hint?: string;
  error?: string;
  children: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <section className="min-w-0 space-y-1.5">
      <div className="flex min-h-5 items-center justify-between gap-1">
        <h4 className="flex items-center gap-1 text-xs font-medium text-foreground">
          <span>{title}</span>
          {required && <span className="text-destructive" aria-hidden="true">*</span>}
        </h4>
        {actions}
      </div>
      {hint && <p className="text-[11px] leading-relaxed text-muted-foreground">{hint}</p>}
      {children}
      {error && (
        <p role="alert" className="text-[11px] text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}

export function Disclosure({title,defaultOpen,children}:{title:string; defaultOpen?:boolean; children:React.ReactNode}) {
  return <details open={defaultOpen} className="group/details min-w-0 border-t border-border/60">
    <summary className="flex cursor-pointer list-none items-center justify-between gap-2 py-3 font-medium [&::-webkit-details-marker]:hidden">
      {title}<ChevronDown className="size-3.5 text-muted-foreground transition-transform group-open/details:rotate-180"/>
    </summary>
    <div className="space-y-4 pb-3">{children}</div>
  </details>;
}

const kinds:Record<string,string> = {string:"文本",boolean:"布尔值",number:"数字",json:"JSON",file:"文件",date_range:"日期范围"};
export function TemplateField({
  label,
  value,
  onChange,
  variables,
  placeholder,
  rows = 3,
  maxLength = 6000,
  expression = false,
  required = false,
  hint,
  error,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  variables: WorkflowVariable[];
  placeholder?: string;
  rows?: number;
  maxLength?: number;
  expression?: boolean;
  required?: boolean;
  hint?: string;
  error?: string;
}) {
  const input=useRef<HTMLTextAreaElement>(null);
  const [range,setRange]=useState<[number,number]|null>(null);
  const [query,setQuery]=useState("");
  const [index,setIndex]=useState(0);
  const filtered=variables.filter(v=>[v.path,v.label,v.group].join(" ").toLowerCase().includes(query.toLowerCase()));
  const open=()=>{
    const el=input.current;
    if(!el)return;
    setQuery("");setIndex(0);
    setRange(document.activeElement===el || el.selectionStart!==0 || el.selectionEnd!==0 ? [el.selectionStart,el.selectionEnd] : [value.length,value.length]);
  };
  const select=(variable:WorkflowVariable)=>{
    if(!range)return;
    const token=expression ? conditionPath(variable.path) : "{{"+variable.path+"}}";
    const next=value.slice(0,range[0])+token+value.slice(range[1]);
    if (next.length>maxLength)return;
    onChange(next);
    setRange(null);
    const offset=range[0]+token.length;
    requestAnimationFrame(()=>{input.current?.focus();input.current?.setSelectionRange(offset,offset)});
  };
  return <Section title={label} required={required} hint={hint} error={error} actions={<button type="button" className={smallButton+" text-indigo-600 dark:text-indigo-400"} aria-expanded={!!range}
    onMouseDown={e=>e.preventDefault()} onClick={()=>range?setRange(null):open()}>
    <Braces className="size-3.5"/>插入变量
  </button>}>
    <textarea ref={input} aria-label={label} rows={rows} maxLength={maxLength} placeholder={placeholder} value={value}
      className={fieldClass+" resize-y "+(expression?"font-mono ":"")+(error?"border-destructive/75 focus:border-destructive focus:ring-destructive/15":"")} onChange={e=>onChange(e.target.value)} onFocus={()=>setRange(null)}
      onKeyDown={e=>{
        if(e.key==="/" && (e.ctrlKey||e.metaKey|| (variables.length && /(^|\s)$/.test(value.slice(0,e.currentTarget.selectionStart)))) && !e.nativeEvent.isComposing){
          e.preventDefault();open();
        }
      }}/>
    {range && <div className="rounded-xl border border-border bg-background p-1 shadow-sm">
      <div className="flex items-center gap-1 px-2">
        <Search className="size-3.5 shrink-0 text-muted-foreground"/>
        <input autoFocus value={query} onChange={e=>{setQuery(e.target.value);setIndex(0)}} className="min-w-0 flex-1 bg-transparent py-2 outline-none"
          placeholder="搜索输入或上游变量" aria-label="搜索变量" onKeyDown={e=>{
            if(e.nativeEvent.isComposing)return;
            if (e.key==="Escape"){e.preventDefault();e.stopPropagation();setRange(null);input.current?.focus()}
            if(e.key==="Enter"){e.preventDefault(); if(filtered[index]) select(filtered[index]);}
            if((e.key==="ArrowDown"||e.key==="ArrowUp")&&filtered.length){
              e.preventDefault();
              const i=(index+(e.key==="ArrowDown"?1:-1)+filtered.length)%filtered.length;
              setIndex(i);
              e.currentTarget.parentElement?.nextElementSibling?.children[i]?.scrollIntoView({block:"nearest"});
            }
          }}/>
        <button type="button" aria-label="关闭变量列表" className={iconButton} onClick={()=>setRange(null)}><X className="size-3.5"/></button>
      </div>
      <div className="max-h-48 overflow-y-auto">
        {filtered.map((v,i)=><button type="button" title={v.path} key={v.path} onMouseEnter={()=>setIndex(i)} onClick={()=>select(v)}
          className={"flex w-full items-center justify-between gap-1 rounded-md px-2 py-1.5 text-left "+(i===index?"bg-muted":"")}>
          <span className="min-w-0 truncate"><span className="text-muted-foreground">{v.group} / </span>{v.label}</span>
          <span className="shrink-0 text-[10px] text-muted-foreground">{kinds[v.kind]??v.kind}</span>
        </button>)}
        {!filtered.length && <p className="px-2 py-3 text-muted-foreground">{variables.length?"没有匹配的变量":"暂无输入或上游变量"}</p>}
      </div>
    </div>}
  </Section>
}

export function conditionPath(path:string){
  return path.split(".").map((part,i)=>i===0 ? part : /^[a-zA-Z][a-zA-Z0-9_]*$/.test(part) ? "."+part : "["+JSON.stringify(part)+"]").join("");
}

type Entry = [string,unknown];
function MappingDialog({variables,initial,keys,stringsOnly,resolve,dismiss}:{
  variables:WorkflowVariable[];initial?:Entry;keys:string[];stringsOnly:boolean
}&ModalComponentProps<Entry>) {
  const [key,setKey]=useState(initial?.[0]??"");
  const original=initial?.[1];
  const [json,setJson]=useState(!stringsOnly && initial!==undefined && typeof original!=="string");
  const [value,setValue]=useState(json ? JSON.stringify(original,null,2):String(original??""));
  const [error,setError]=useState("");
  return <form className="space-y-4 text-xs" onSubmit={e=>{
    e.preventDefault();
    const name=key.trim();
    if(!name||["__proto__","prototype","constructor"].includes(name))return setError("请填写有效的参数名");
    if(name!==initial?.[0]&&keys.includes(name))return setError("已存在同名参数");
    try{resolve([name,json?JSON.parse(value):value]);}catch{setError("请填写有效的 JSON 值")}
  }}>
    <h3 className="text-sm font-semibold">{initial?"编辑":"添加"}{stringsOnly?"输入映射":"工具参数"}</h3>
    <label className="block space-y-1">参数名<input autoFocus className={fieldClass} value={key} onChange={e=>setKey(e.target.value)} required/></label>
    {!stringsOnly && <label className="flex items-center gap-2"><input type="checkbox" checked={json} onChange={e=>setJson(e.target.checked)}/>按 JSON 传入数字、布尔值、数组或对象</label>}
    <TemplateField label={json?"JSON 值":"参数值"} value={value} onChange={setValue} variables={variables} rows={3} placeholder={json?'例如 10 或 ["a","b"]':"输入文本或选择上游变量"}/>
    {error&&<p role="alert" className="text-destructive">{error}</p>}
    <FormActions dismiss={dismiss}/>
  </form>;
}

export function MappingFields({title,values,variables,stringsOnly=false,onChange}:{
  title:string;values:Record<string,unknown>;variables:WorkflowVariable[];stringsOnly?:boolean;onChange:(next:Record<string,unknown>)=>void;
}){
  const modal=useModalHost();
  const edit=async (initial?:Entry)=>{
    const next=await modal.open(MappingDialog,{variables,initial,keys:Object.keys(values),stringsOnly});
    if(!next)return;
    const entries=Object.entries(values);
    onChange(Object.fromEntries(initial?entries.map(entry=>entry[0]===initial[0]?next:entry):[...entries,next]));
  };
  return <Section title={title} actions={<button type="button" className={smallButton} onClick={()=>void edit()}><Plus className="size-3.5"/>添加</button>}>
    {Object.entries(values).map(([key,value])=><div className="flex items-center gap-1 rounded-lg bg-muted/60 p-1" key={key}>
      <button type="button" onClick={()=>void edit([key,value])} className="flex min-w-0 flex-1 items-center gap-2 px-1.5 py-1 text-left">
        <strong className="max-w-[42%] truncate font-medium">{key}</strong>
        <span className="min-w-0 truncate text-muted-foreground">{typeof value==="string"?value:JSON.stringify(value)}</span>
      </button>
      <button type="button" className={iconButton} aria-label={"删除参数 "+key} onClick={()=>onChange(Object.fromEntries(Object.entries(values).filter(([k])=>k!==key)))}><X className="size-3.5"/></button>
    </div>)}
  </Section>;
}
