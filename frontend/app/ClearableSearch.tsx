'use client';

import {useRef,type InputHTMLAttributes} from 'react';
import AppIcon from './AppIcon';

type Props = Omit<InputHTMLAttributes<HTMLInputElement>,'value'|'onChange'|'type'> & {
 value:string; onChange:(value:string)=>void; onClear?:()=>void; clearDisabled?:boolean;
};

/** A normal search input with an explicit keyboard-accessible clear control. */
export default function ClearableSearch({value,onChange,onClear,clearDisabled=false,disabled,...props}:Props){
 const input=useRef<HTMLInputElement>(null);
 return <span className="clearable-search"><input {...props} ref={input} type="search" value={value} disabled={disabled} onChange={event=>onChange(event.target.value)}/>{value!==''&&<button type="button" className="search-clear" aria-label="Очистить поиск" title="Очистить поиск" disabled={disabled||clearDisabled} onClick={()=>{onChange('');onClear?.();input.current?.focus()}}><AppIcon name="close"/></button>}</span>;
}
