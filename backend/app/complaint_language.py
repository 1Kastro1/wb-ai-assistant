"""Conservative coverage for different phrasings of existing complaint grounds.

The entire normalized clause must match. These patterns are not keyword
filters, a new WB policy, or a judgment about the legitimacy of a review.
"""
import re

MAX_MODEL_MESSAGE = 740

# Explicit failure to receive an order, without any evaluation of the item.
# A standalone exact match may use the existing deterministic draft path.
NONRECEIPT = re.compile(
    r'(?:'
    r'(?:заказ|товар|посылка) (?:так и |до сих пор |все еще )?не '
    r'(?:пришел|пришла|пришло|доставлен[а]?|получен[а]?)|'
    r'(?:так и |до сих пор |все еще )?не (?:получил[а]?|получили|получаю) (?:заказ|товар|посылку)|'
    r'(?:я|мы) (?:так и |до сих пор |все еще )?не (?:получил[а]?|получили) (?:заказ|товар|посылку)|'
    r'(?:заказ|товар|посылку) (?:так и |до сих пор |все еще )?не '
    r'(?:получил[а]?|получили|привезли|доставили|выдали)|'
    r'(?:так и |до сих пор )?не (?:привезли|доставили|выдали) (?:заказ|товар|посылку)|'
    r'(?:так и |до сих пор )?не (?:пришел|пришла|пришло) (?:заказ|товар|посылка)|'
    r'(?:заказ|посылку|товар) (?:мне|нам) (?:так и |до сих пор )?не (?:доставили|привезли|выдали)|'
    r'(?:мне|нам) (?:так и |до сих пор )?не (?:доставили|привезли|выдали) (?:заказ|товар|посылку)|'
    r'до сих пор (?:нет заказа|нет посылки)|'
    r'(?:не дождал(?:ся|ась)|так и не дождал(?:ся|ась)) (?:заказа|посылки|доставки)'
    r')'
)

# Other logistics-only clauses still require both existing model verdicts.
# Never infer the quality, completeness or identity of an actual item.
LOGISTICS_VARIANTS = re.compile(
    r'(?:'
    r'(?:(?:очень|слишком|ужасно) )?долго (?:доставляли (?:заказ|товар|посылку)|(?:шел|шла) (?:заказ|товар|посылка))|'
    r'(?:(?:очень|слишком|ужасно) )?долго (?:ждал[а]?|ждали) (?:заказ|доставку|посылку)|'
    r'доставка (?:(?:очень|слишком|ужасно) )?(?:долгая|медленная)|'
    r'(?:заказ|посылка|товар) (?:(?:очень|слишком) )?долго (?:шел|шла|доставлялся|доставлялась)|'
    r'(?:доставку|выдачу заказа) (?:снова |опять |уже )?(?:задержали|перенесли|отменили)|'
    r'(?:заказ|посылка) (?:снова |опять )?(?:задерживается|опаздывает)|'
    r'(?:доставка|выдача заказа) (?:снова |опять )?(?:задерживается|перенесена|отменена)|'
    r'(?:пвз|пункт выдачи) (?:был закрыт|закрыли|не открыли|сегодня закрыт|не работает)|'
    r'(?:в пвз|в пункте выдачи) (?:не выдали (?:заказ|товар|посылку)|нет заказа|нет посылки)|'
    r'(?:заказ|посылку) (?:потеряли|не нашли) (?:в пвз|в пункте выдачи|при доставке|в пути)|'
    r'(?:жду|ожидаю) (?:заказ|посылку|доставку) (?:уже )?'
    r'(?:[1-9][0-9]?|один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|две) '
    r'(?:день|дня|дней|неделю|недели|недель|месяц|месяца|месяцев)|'
    r'(?:жду|ожидаю) (?:заказ|посылку|доставку) (?:до сих пор|все еще)|'
    r'(?:до сих пор|все еще) (?:жду|ожидаю) (?:заказ|посылку|доставку)'
    r')'
)


def context_available(review):
    # The WB importer marks a linked review that could not be fetched.
    # A missing supplement may contain a genuine product complaint.
    return not bool((getattr(review, 'sections', None) or {}).get('_context_pending'))


def clauses(review, original):
    """Match complete clauses, including a known importer-added label.

    Only the literal generated supplement label is removed, only when its
    complete suffix equals the separately stored supplement. No buyer
    sentence, field, or arbitrary label is discarded. The evidence and
    model prompts continue to contain the original full message.
    """
    supplement = (getattr(review, 'sections', None) or {}).get('supplement')
    if isinstance(supplement, str) and supplement.strip():
        supplement = supplement.strip()
        marker = 'Дополнение покупателя: ' + supplement
        if original == marker:
            original = supplement
        elif original.endswith('\n' + marker):
            original = original[:-len(marker)] + supplement
    normalized = original.casefold().replace('ё', 'е')
    return [' '.join(part.split()) for part in re.split(r'[.!?…;,\n]+', normalized) if part.strip()]
