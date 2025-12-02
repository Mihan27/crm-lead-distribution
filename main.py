# Mini-CRM для распределения лидов между операторами
# Всё в одном файле для удобства

from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import create_engine, Column, Integer, String, Boolean, ForeignKey, DateTime
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session, relationship
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
import random

# ============================================
# DATABASE SETUP
# ============================================

SQLALCHEMY_DATABASE_URL = "sqlite:///./crm_final.db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    """Dependency для получения сессии БД"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ============================================
# MODELS (SQLAlchemy)
# ============================================

class Operator(Base):
    """Оператор - сотрудник, обрабатывающий обращения"""
    __tablename__ = "operators"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    is_active = Column(Boolean, default=True)
    max_load = Column(Integer, default=10)

    competencies = relationship("OperatorCompetency", back_populates="operator")
    inquiries = relationship("Inquiry", back_populates="operator")


class Source(Base):
    """Источник - канал/бот, откуда приходят лиды"""
    __tablename__ = "sources"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)

    competencies = relationship("OperatorCompetency", back_populates="source")
    inquiries = relationship("Inquiry", back_populates="source")


class OperatorCompetency(Base):
    """Компетенция - вес оператора для конкретного источника"""
    __tablename__ = "operator_competencies"

    id = Column(Integer, primary_key=True, index=True)
    operator_id = Column(Integer, ForeignKey("operators.id"), nullable=False)
    source_id = Column(Integer, ForeignKey("sources.id"), nullable=False)
    weight = Column(Integer, default=1)

    operator = relationship("Operator", back_populates="competencies")
    source = relationship("Source", back_populates="competencies")


class Lead(Base):
    """Лид - конечный клиент"""
    __tablename__ = "leads"

    id = Column(Integer, primary_key=True, index=True)
    external_id = Column(String, unique=True, nullable=False)
    name = Column(String)
    phone = Column(String)
    email = Column(String)

    inquiries = relationship("Inquiry", back_populates="lead")


class Inquiry(Base):
    """Обращение - факт контакта лида через источник"""
    __tablename__ = "inquiries"

    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id"), nullable=False)
    source_id = Column(Integer, ForeignKey("sources.id"), nullable=False)
    operator_id = Column(Integer, ForeignKey("operators.id"), nullable=True)

    status = Column(String, default="active")
    message = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

    lead = relationship("Lead", back_populates="inquiries")
    source = relationship("Source", back_populates="inquiries")
    operator = relationship("Operator", back_populates="inquiries")


# ============================================
# SCHEMAS (Pydantic)
# ============================================

class OperatorCreate(BaseModel):
    name: str
    is_active: bool = True
    max_load: int = 10

class OperatorUpdate(BaseModel):
    is_active: Optional[bool] = None
    max_load: Optional[int] = None

class OperatorResponse(BaseModel):
    id: int
    name: str
    is_active: bool
    max_load: int
    current_load: int

    class Config:
        from_attributes = True

class SourceCreate(BaseModel):
    name: str

class SourceResponse(BaseModel):
    id: int
    name: str

    class Config:
        from_attributes = True

class CompetencyCreate(BaseModel):
    operator_id: int
    source_id: int
    weight: int = 1

class CompetencyResponse(BaseModel):
    id: int
    operator_id: int
    source_id: int
    weight: int

    class Config:
        from_attributes = True

class LeadCreate(BaseModel):
    external_id: str
    name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None

class LeadResponse(BaseModel):
    id: int
    external_id: str
    name: Optional[str]
    phone: Optional[str]
    email: Optional[str]

    class Config:
        from_attributes = True

class InquiryCreate(BaseModel):
    lead_external_id: str
    source_id: int
    message: Optional[str] = None
    lead_name: Optional[str] = None
    lead_phone: Optional[str] = None
    lead_email: Optional[str] = None

class InquiryResponse(BaseModel):
    id: int
    lead_id: int
    source_id: int
    operator_id: Optional[int]
    status: str
    message: Optional[str]
    created_at: datetime
    assigned_operator: Optional[str] = None

    class Config:
        from_attributes = True


# ============================================
# BUSINESS LOGIC (Service Layer)
# ============================================

class DistributionService:
    """Сервис для распределения обращений между операторами"""

    @staticmethod
    def get_operator_current_load(db: Session, operator_id: int) -> int:
        """Получить текущую нагрузку оператора (активные обращения)"""
        return db.query(Inquiry).filter(
            Inquiry.operator_id == operator_id,
            Inquiry.status == "active"
        ).count()

    @staticmethod
    def get_available_operators(db: Session, source_id: int) -> List[tuple]:
        """
        Получить доступных операторов для источника
        Возвращает список кортежей (operator, weight)
        """
        competencies = db.query(OperatorCompetency).filter(
            OperatorCompetency.source_id == source_id
        ).all()

        available = []
        for comp in competencies:
            operator = comp.operator

            if not operator.is_active:
                continue

            current_load = DistributionService.get_operator_current_load(db, operator.id)
            if current_load >= operator.max_load:
                continue

            available.append((operator, comp.weight))

        return available

    @staticmethod
    def select_operator_by_weight(available_operators: List[tuple]) -> Optional[Operator]:
        """
        Выбрать оператора случайным образом с учетом весов
        Алгоритм: weighted random choice
        """
        if not available_operators:
            return None

        operators = [op for op, _ in available_operators]
        weights = [weight for _, weight in available_operators]

        selected = random.choices(operators, weights=weights, k=1)[0]
        return selected

    @staticmethod
    def distribute_inquiry(
        db: Session,
        lead_external_id: str,
        source_id: int,
        message: Optional[str] = None,
        lead_data: Optional[dict] = None
    ) -> Inquiry:
        """
        Главная функция распределения обращения

        1. Найти или создать лида
        2. Найти доступных операторов для источника
        3. Выбрать оператора по весам
        4. Создать обращение
        """
        # 1. Найти или создать лида
        lead = db.query(Lead).filter(
            Lead.external_id == lead_external_id
        ).first()

        if not lead:
            lead = Lead(
                external_id=lead_external_id,
                name=lead_data.get("name") if lead_data else None,
                phone=lead_data.get("phone") if lead_data else None,
                email=lead_data.get("email") if lead_data else None
            )
            db.add(lead)
            db.commit()
            db.refresh(lead)

        # 2. Найти доступных операторов
        available_operators = DistributionService.get_available_operators(db, source_id)

        # 3. Выбрать оператора
        selected_operator = DistributionService.select_operator_by_weight(available_operators)

        # 4. Создать обращение
        inquiry = Inquiry(
            lead_id=lead.id,
            source_id=source_id,
            operator_id=selected_operator.id if selected_operator else None,
            message=message,
            status="active"
        )
        db.add(inquiry)
        db.commit()
        db.refresh(inquiry)

        return inquiry


# ============================================
# FASTAPI APPLICATION
# ============================================

# Создание таблиц
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Mini-CRM Lead Distribution")


# ============================================
# ENDPOINTS: Operators
# ============================================

@app.post("/operators/", response_model=OperatorResponse)
def create_operator(operator: OperatorCreate, db: Session = Depends(get_db)):
    """Создать оператора"""
    db_operator = Operator(**operator.dict())
    db.add(db_operator)
    db.commit()
    db.refresh(db_operator)

    current_load = DistributionService.get_operator_current_load(db, db_operator.id)
    response = OperatorResponse(
        id=db_operator.id,
        name=db_operator.name,
        is_active=db_operator.is_active,
        max_load=db_operator.max_load,
        current_load=current_load
    )
    return response

@app.get("/operators/", response_model=List[OperatorResponse])
def list_operators(db: Session = Depends(get_db)):
    """Получить список всех операторов"""
    operators = db.query(Operator).all()
    response = []
    for op in operators:
        current_load = DistributionService.get_operator_current_load(db, op.id)
        response.append(OperatorResponse(
            id=op.id,
            name=op.name,
            is_active=op.is_active,
            max_load=op.max_load,
            current_load=current_load
        ))
    return response

@app.patch("/operators/{operator_id}")
def update_operator(
    operator_id: int,
    update_data: OperatorUpdate,
    db: Session = Depends(get_db)
):
    """Обновить активность и лимит оператора"""
    operator = db.query(Operator).filter(Operator.id == operator_id).first()
    if not operator:
        raise HTTPException(status_code=404, detail="Operator not found")

    if update_data.is_active is not None:
        operator.is_active = update_data.is_active
    if update_data.max_load is not None:
        operator.max_load = update_data.max_load

    db.commit()
    return {"message": "Operator updated"}


# ============================================
# ENDPOINTS: Sources
# ============================================

@app.post("/sources/", response_model=SourceResponse)
def create_source(source: SourceCreate, db: Session = Depends(get_db)):
    """Создать источник (бот)"""
    db_source = Source(**source.dict())
    db.add(db_source)
    db.commit()
    db.refresh(db_source)
    return db_source

@app.get("/sources/", response_model=List[SourceResponse])
def list_sources(db: Session = Depends(get_db)):
    """Получить список источников"""
    return db.query(Source).all()


# ============================================
# ENDPOINTS: Competencies
# ============================================

@app.post("/competencies/", response_model=CompetencyResponse)
def create_competency(comp: CompetencyCreate, db: Session = Depends(get_db)):
    """Настроить вес оператора для источника"""
    db_comp = OperatorCompetency(**comp.dict())
    db.add(db_comp)
    db.commit()
    db.refresh(db_comp)
    return db_comp

@app.get("/competencies/", response_model=List[CompetencyResponse])
def list_competencies(db: Session = Depends(get_db)):
    """Получить все настройки весов"""
    return db.query(OperatorCompetency).all()


# ============================================
# ENDPOINTS: Inquiries (ГЛАВНЫЙ!)
# ============================================

@app.post("/inquiries/", response_model=InquiryResponse)
def create_inquiry(inquiry_data: InquiryCreate, db: Session = Depends(get_db)):
    """
    Создать обращение (главная функция распределения!)

    Логика:
    1. Найти/создать лида по external_id
    2. Найти доступных операторов для источника
    3. Выбрать оператора по весам
    4. Создать обращение
    """
    lead_data = {
        "name": inquiry_data.lead_name,
        "phone": inquiry_data.lead_phone,
        "email": inquiry_data.lead_email
    }

    inquiry = DistributionService.distribute_inquiry(
        db=db,
        lead_external_id=inquiry_data.lead_external_id,
        source_id=inquiry_data.source_id,
        message=inquiry_data.message,
        lead_data=lead_data
    )

    operator_name = inquiry.operator.name if inquiry.operator else None

    return InquiryResponse(
        id=inquiry.id,
        lead_id=inquiry.lead_id,
        source_id=inquiry.source_id,
        operator_id=inquiry.operator_id,
        status=inquiry.status,
        message=inquiry.message,
        created_at=inquiry.created_at,
        assigned_operator=operator_name
    )

@app.get("/inquiries/", response_model=List[InquiryResponse])
def list_inquiries(db: Session = Depends(get_db)):
    """Получить список всех обращений"""
    inquiries = db.query(Inquiry).all()
    response = []
    for inq in inquiries:
        operator_name = inq.operator.name if inq.operator else None
        response.append(InquiryResponse(
            id=inq.id,
            lead_id=inq.lead_id,
            source_id=inq.source_id,
            operator_id=inq.operator_id,
            status=inq.status,
            message=inq.message,
            created_at=inq.created_at,
            assigned_operator=operator_name
        ))
    return response


# ============================================
# ENDPOINTS: Leads
# ============================================

@app.get("/leads/", response_model=List[LeadResponse])
def list_leads(db: Session = Depends(get_db)):
    """Получить список лидов"""
    return db.query(Lead).all()

@app.get("/leads/{lead_id}/inquiries")
def get_lead_inquiries(lead_id: int, db: Session = Depends(get_db)):
    """Получить все обращения конкретного лида"""
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    inquiries = db.query(Inquiry).filter(
        Inquiry.lead_id == lead_id
    ).all()

    return {
        "lead": lead,
        "inquiries_count": len(inquiries),
        "inquiries": inquiries
    }


# ============================================
# ENDPOINTS: Stats
# ============================================

@app.get("/stats/distribution")
def get_distribution_stats(db: Session = Depends(get_db)):
    """Статистика распределения обращений"""
    operators = db.query(Operator).all()
    stats = []

    for op in operators:
        inquiries = db.query(Inquiry).filter(
            Inquiry.operator_id == op.id
        ).all()

        stats.append({
            "operator_id": op.id,
            "operator_name": op.name,
            "total_inquiries": len(inquiries),
            "active_inquiries": len([i for i in inquiries if i.status == "active"]),
            "is_active": op.is_active,
            "max_load": op.max_load
        })

    return {"distribution": stats}

@app.get("/")
def root():
    return {
        "message": "Mini-CRM Lead Distribution API",
        "docs": "/docs",
        "endpoints": {
            "operators": "/operators/",
            "sources": "/sources/",
            "competencies": "/competencies/",
            "inquiries": "/inquiries/",
            "leads": "/leads/"
        }
    }