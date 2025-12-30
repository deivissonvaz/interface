# modelos/log.py
from datetime import datetime
from extensions import db
import logging

class LogEntry(db.Model):
    __tablename__ = 'log_entries'

    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.DateTime, index=True, default=datetime.utcnow)
    level = db.Column(db.String(20), default='INFO')  # Ex: INFO, WARNING, ERROR, CRITICAL
    action = db.Column(db.String(128), nullable=False) # Título ou mensagem curta
    resource = db.Column(db.String(256), nullable=True) # Qual arquivo/rota
    details = db.Column(db.Text, nullable=True) # Stacktrace ou mensagem longa
    ip_address = db.Column(db.String(45), nullable=True) # IPv4 ou IPv6

    # Vínculo com o Usuário (Agora opcional)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    user = db.relationship('User', backref=db.backref('logs', lazy='dynamic'))

    def __repr__(self):
        return f'<LogEntry [{self.level}] {self.action} at {self.timestamp}>'

    @staticmethod
    def add_log(timestamp, action, user_id=None, level='INFO', resource=None, details=None, ip_address=None):
        """
        Salva log no banco de forma segura.

        Recebe 'timestamp' (datetime.datetime com fuso horário de Brasília)
        e remove a informação de fuso para salvar no DB como hora local (BRT).
        """

        # 1. Converte o timestamp AWARE (com fuso) para NAIVE (sem fuso)
        #    Isso é necessário para que a maioria dos DBs (que esperam DATETIME simples)
        #    salve a hora CORRETA (BRT) sem dar erro de compatibilidade de timezone.
        if timestamp.tzinfo is not None and timestamp.tzinfo.utcoffset(timestamp) is not None:
            # Usa .replace(tzinfo=None) para manter a hora (BRT) e remover a info de fuso.
            timestamp_to_save = timestamp.replace(tzinfo=None)
        else:
            # Fallback se por algum motivo o timestamp já veio sem fuso (naive)
            timestamp_to_save = timestamp

        try:
            new_log = LogEntry(
                # 2. Usa o novo timestamp (já em BRT, sem info de fuso)
                timestamp=timestamp_to_save,
                user_id=user_id,
                level=level,
                action=action,
                resource=resource,
                details=details,
                ip_address=ip_address
            )
            db.session.add(new_log)
            db.session.commit()
        except Exception as e:
            # Fallback: Se o banco falhar, imprime no console para não perder o erro
            print(f"ERRO CRÍTICO AO SALVAR LOG NO BANCO: {e}")
            db.session.rollback()