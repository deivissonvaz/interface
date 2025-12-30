from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, BooleanField, SelectField
from wtforms.validators import DataRequired, Email, Length, EqualTo, Optional, ValidationError
from utils import is_valid_cnpj

# Validador customizado para CNPJ
class ValidCNPJ:
    def __init__(self, message='CNPJ inválido.'):
        self.message = message

    def __call__(self, form, field):
        if not is_valid_cnpj(field.data):
            raise ValidationError(self.message)

# Formulário de Login
class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Senha', validators=[DataRequired()])
    remember_me = BooleanField('Lembrar-me')
    submit = SubmitField('Login')

# Formulário de Cadastro/Gerenciamento de Usuário (Admin)
class RegistrationForm(FlaskForm):
    nome_completo = StringField('Nome Completo', validators=[DataRequired(), Length(min=2, max=100)])
    email = StringField('Email', validators=[DataRequired(), Email(), Length(max=120)])
    password = PasswordField('Senha', validators=[DataRequired(), Length(min=8)])
    password2 = PasswordField(
        'Repita a Senha', validators=[DataRequired(), EqualTo('password')]
    )
    role_id = SelectField('Perfil', coerce=int, validators=[DataRequired()])
    submit = SubmitField('Registrar Usuário')

# Formulário para alterar a própria senha
class ChangePasswordForm(FlaskForm):
    current_password = PasswordField('Senha Atual', validators=[DataRequired()])
    new_password = PasswordField('Nova Senha', validators=[
        DataRequired(),
        Length(min=8, message='A senha deve ter pelo menos 8 caracteres.')
    ])
    confirm_password = PasswordField(
        'Confirme a Nova Senha',
        validators=[
            DataRequired(),
            EqualTo('new_password', message='As senhas não coincidem.')
        ]
    )
    submit = SubmitField('Alterar Senha')


class LogFilterForm(FlaskForm):
    # Campo para filtrar por e-mail do usuário
    user_email = StringField('E-mail do Usuário', validators=[Optional()])

    # Campo para filtrar por tipo de ação.
    # As choices serão preenchidas dinamicamente na rota.
    action_type = SelectField('Tipo de Ação', coerce=str, validators=[Optional()])

    submit = SubmitField('Aplicar Filtros')


# Formulário para criar novo projeto
class NewProjectForm(FlaskForm):
    project_name = StringField('Nome do Projeto', validators=[DataRequired(), Length(min=3, max=200)])
    nup_sei = StringField('NUP/SEI do Processo', validators=[DataRequired(), Length(min=10)])
    cnpj = StringField('CNPJ', validators=[DataRequired(), Length(min=11), ValidCNPJ(message='CNPJ inválido. Verifique os dígitos verificadores.')])
    submit = SubmitField('Criar Projeto')