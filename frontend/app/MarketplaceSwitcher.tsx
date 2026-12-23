'use client';

type Store = {id:string; name:string; provider:string; connected?:boolean; can_operate?:boolean; publication_state?:string|null};

const label:Record<string,string> = {wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const publicationLabels={enabled:'Выгрузка включена',paused:'Выгрузка приостановлена',disabled:'Выгрузка выключена'} as const;
type PublicationState=keyof typeof publicationLabels|'unknown';

function knownPublication(value:Store['publication_state']):PublicationState {
  return value==='enabled'||value==='paused'||value==='disabled'?value:'unknown';
}

export default function MarketplaceSwitcher({stores,active,busy,onSelect,decoration}:{decoration?:React.ReactNode;stores:Store[];active:string;busy:boolean;onSelect:(id:string)=>void}) {
  return <div className="market-switcher" aria-label="Выбор маркетплейса">
    {decoration}
    <p className="nav-label">МАГАЗИНЫ</p>
    {!stores.length&&<p className="muted">Магазины пока не добавлены.</p>}
    {stores.map(store => {
      const state=knownPublication(store.publication_state);
      const publication=state==='unknown'?'Состояние выгрузки недоступно':publicationLabels[state];
      const connection=store.connected?'API подключён':'API не подключён';
      const name=(label[store.provider]||store.provider)+' · '+store.name;
      const description=publication+' · '+connection;
      return <button key={store.id} type="button" className={active===store.id?'active':''} disabled={busy} aria-label={name} aria-description={description} title={name+' · '+description} onClick={()=>onSelect(store.id)} aria-current={active===store.id?'page':undefined}>
        <span className={'market-symbol '+store.provider}>{store.provider==='wb'?'W':store.provider==='ozon'?'O':'Я'}</span>
        <span className="market-copy"><b>{label[store.provider]||store.provider}</b><small>{store.name}{store.can_operate===false?' · просмотр':''}</small>{state!=='unknown'&&<small className={'market-publication '+state}>{publication}</small>}</span>
        <span className="market-publication-light" data-publication-state={state} role="img" aria-label={description} title={description}/>
      </button>;
    })}
  </div>;
}
