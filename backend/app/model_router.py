from .config import MODEL, SUPERVISOR_MODEL, OLLAMA_PRIMARY_THREADS
from .db import Session, setting


class ModelRouter:
    """All task classes stay local. The installed model is reused by default."""
    # Ollama 0.11 reloads the same weights when the context window changes.
    # Policy verification already requires a stable 16K runner. Use that
    # same size for ordinary generation, preserving each mode's output budget.
    # Keep one loaded model and leave the separate supervisor profile intact.
    PRIMARY_CONTEXT = 16384
    PROFILES = {'economy':(PRIMARY_CONTEXT,256),
                'normal':(PRIMARY_CONTEXT,768),
                'quality':(PRIMARY_CONTEXT,1536)}

    @staticmethod
    def supervisor_available():
        return bool(SUPERVISOR_MODEL and ':' in SUPERVISOR_MODEL and '/' not in SUPERVISOR_MODEL
                    and 'cloud' not in SUPERVISOR_MODEL.casefold()
                    and SUPERVISOR_MODEL.split(':')[0].casefold() != MODEL.split(':')[0].casefold())

    @staticmethod
    def primary_options(context, predict):
        options={'num_ctx':context,'num_predict':predict,'temperature':0.2}
        if OLLAMA_PRIMARY_THREADS is not None:
            # Load-time runner option: keep one identical value for draft,
            # structured repair and complete owner-rule verification.
            options['num_thread']=OLLAMA_PRIMARY_THREADS
        return options

    def choose(self, task='STANDARD'):
        if task == 'REPLY_SUPERVISOR':
            if not self.supervisor_available():
                raise ValueError('Для независимой проверки требуется отдельная модель Ollama')
            return {'model': SUPERVISOR_MODEL,
                    'options': {'num_ctx': 4096, 'num_predict': 256, 'temperature': 0}}
        # Policy verification has a fixed profile. Keep it independent of an
        # extra DB connection (previews may use their own isolated DB session).
        if task=='OWNER_RULES':
            # Keep one runner size across the whole policy plan. Changing
            # windows between groups evicts the shared evidence prefix.
            return {'model':MODEL,'options':self.primary_options(self.PRIMARY_CONTEXT,512)}
        with Session() as db:
            mode=setting(db,'performance_mode','normal')
        context,predict=self.PROFILES.get(mode,self.PROFILES['normal'])
        if task=='FAST':predict=min(predict,256)
        return {'model':MODEL,'options':self.primary_options(context,predict)}

