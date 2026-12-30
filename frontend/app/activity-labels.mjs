const paths={'/memory/preview':'Проверен пример ответа по правилу','/fitment/catalogs/preview':'Проверен файл кросс-каталога','/fitment/catalogs/import':'Загружен кросс-каталог','/settings/wb-token':'Обновлено подключение Wildberries','/settings/wb-test':'Проверено подключение Wildberries','/settings/assistant':'Изменено состояние ассистента','/auto-replies/start':'Автоответы запущены','/auto-replies/pause':'Автоответы приостановлены','/jobs/drafts':'Начата подготовка ответов','/jobs/single-draft':'Начата подготовка нового ответа','/jobs/question-drafts':'Начата подготовка ответов на вопросы','/actions/publish':'Ответы подготовлены к публикации','/settings/schedule':'Расписание изменено','/settings/search':'Изменён поиск инструкций','/settings/performance':'Изменён режим генерации','/memory/propose':'Предложено новое правило','/portable/sync-now':'Создана резервная копия','/settings/portable-sync':'Изменено резервное копирование','/auth/logout':'Выход из профиля','/auth/password':'Пароль изменён','/stores':'Добавлен магазин','/chat':'Работа с ассистентом'};
const events={product_knowledge_refreshed:'Обновлена проверенная база знаний товаров',rule_enabled:'Правило включено',rule_disabled:'Правило отключено',registration_accepted:'Заявка на регистрацию принята',registration_rejected:'Заявка на регистрацию отклонена',user_deleted:'Пользователь удалён',rule_proposed:'Предложено новое правило',rule_updated:'Предложенное правило изменено',rule_added:'Правило добавлено в память',rule_deleted:'Правило удалено из памяти',rule_rejected:'Предложенное правило отклонено'};
/** @param {any} item */
export function activityDescription(item){
 if(item.details?.event==='wb_external_reply_edit')return 'Обнаружено изменение опубликованного ответа в Wildberries · артикул '+(item.details.product_id||'—');
 if(item.details?.event==='scheduled_publication_completed'){
  const counts=item.current_publication;
  if(!counts)return `Автоматическая выгрузка завершена: отправлено ${item.details.published??0}, требуют сверки ${item.details.uncertain??0}`;
  const labels={published:'опубликовано',answer_pending:'на модерации',uncertain:'требуют сверки',mismatch:'расхождения',rejected:'отклонено',retryable:'ожидают повтора'};
  return 'Автоматическая выгрузка · сейчас '+Object.entries(labels).filter(([key])=>counts[key]>0).map(([key,label])=>label+' '+counts[key]).join(', ');
 }
 if(item.details?.event==='owner_policy_cleanup')return `Обновлены правила ответов: архивировано ${item.details.archived??0}, добавлено ${item.details.created??0}. Сохранённые тексты поставлены на перепроверку`;
 if(item.details?.event==='job_failed'&&item.details.job_kind==='scheduled_publication')return 'Автоматическая выгрузка завершилась с ошибкой';
 if(item.details?.event==='job_failed')return ['products','reviews','questions'].includes(item.details.job_kind)?'Синхронизация завершилась с ошибкой':'Подготовка ответов завершилась с ошибкой';
 if(Number(item.status)>=400)return 'Ошибка выполнения действия';
 const path=item.path||'',event=item.details?.event;
 if(events[event])return events[event];
 if(paths[path])return paths[path];
 if(path.startsWith('/jobs/sync/'))return 'Начата синхронизация '+(path.endsWith('reviews')?'отзывов':path.endsWith('questions')?'вопросов':'товаров');
 if(path.startsWith('/memory/')&&item.method==='DELETE')return 'Правило удалено из памяти';
 if(path.startsWith('/actions/')&&path.endsWith('/memory'))return 'Предложенное правило изменено';
 if(path.startsWith('/actions/')&&path.endsWith('/confirm'))return 'Операция подтверждена';
 if(path.startsWith('/actions/')&&path.endsWith('/cancel'))return 'Операция отменена';
 if(path.startsWith('/actions/')&&item.method==='DELETE')return 'Операция удалена';
 if(path.startsWith('/drafts/')&&path.endsWith('/feedback'))return 'Оценён подготовленный ответ';
 if(path.startsWith('/drafts/')&&item.method==='PATCH')return 'Ответ покупателю отредактирован';
 if(path.startsWith('/products/')&&path.includes('/facts'))return item.method==='DELETE'?'Удалён факт о товаре':path.endsWith('/verify')?'Подтверждён источник информации о товаре':'Добавлены сведения о товаре';
 if(path.startsWith('/users/'))return 'Изменена учётная запись сотрудника';
 if(path==='/users')return 'Добавлен сотрудник';
 if(path.startsWith('/stores/')&&path.endsWith('/activate'))return 'Выбран магазин';
 if(path.startsWith('/settings/'))return 'Настройки магазина изменены';
 if(path.startsWith('/jobs/'))return path.endsWith('/retry')?'Обработка запущена повторно':path.endsWith('/cancel')?'Обработка остановлена':'Обработка запущена';
 return 'Изменение в приложении';
}
