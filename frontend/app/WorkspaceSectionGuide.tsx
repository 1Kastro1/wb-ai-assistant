import AppIcon from './AppIcon';

const sections={
 'Ассистент': {group:'Работа команды', detail:'Разберите обращения и подготовьте ответы в диалоге.'},
 'Отзывы': {group:'Обратная связь', detail:'Найдите нужные отзывы, подготовьте черновики и проверьте ответы.'},
 'Вопросы': {group:'Обратная связь', detail:'От вопросов о товаре до проверенного ответа: всё в списке ниже.'},
 'Товары': {group:'Сведения о товарах', detail:'Ищите по названию или артикулу и проверяйте, что известно о товаре.'},
 'Аналитика': {group:'Показатели', detail:'Сначала сравните магазины, затем изучите детали выбранного магазина.'},
 'Сторнирование штрафов': {group:'Финансы · Wildberries', detail:'Подготовьте документы по контрольному замеру. Раздел не отправляет обращение за вас.'},
 'Библиотека ответов': {group:'Качество ответов', detail:'Проверьте, какие ответы можно использовать повторно, а какие требуют разбора.'},
 'AI Skills': {group:'Автоматизация', detail:'Просмотрите навыки и состояние инструментов подготовки ответов.'},
 'История действий': {group:'Контроль', detail:'Найдите сохранённые действия и ошибки по типу события.'},
 'Уведомления': {group:'Контроль', detail:'Проверьте активные проблемы или найдите событие в истории.'},
 'Память': {group:'Качество ответов', detail:'Настройте, как ассистент отвечает на отзывы и вопросы.'},
 'Настройки': {group:'Управление', detail:'Управляйте подключениями, ответами и доступными настройками.'},
} satisfies Record<string,{group:string;detail:string}>;
type SectionName=keyof typeof sections;

export default function WorkspaceSectionGuide({page}:{page:string}){
 const section=Object.hasOwn(sections,page)?sections[page as SectionName]:undefined;
 if(!section)return null;
 return <div className="workspace-section-guide">
  <span className="workspace-section-icon" aria-hidden="true"><AppIcon name={page}/></span>
  <div><b>{section.group}</b><p>{section.detail}</p></div>
 </div>;
}