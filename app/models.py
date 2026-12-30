"""
models.py — SQLAlchemy Database Models

Defines all ORM models for the C&R Vault application. Each class maps to
a PostgreSQL table and includes all columns, relationships, and constraints.

Tables:
    ffls        — Licensed FFL dealers and their contact information
    individuals — Private individuals involved in transfers
    firearms    — Main inventory (ATF A&D record fields + extended details)
    attachments — Files (photos, PDFs, scans) linked to any record type
    users       — Application user accounts with role-based access

ATF Compliance Note:
    The Firearm model captures all fields required by 27 CFR 478.125 for
    C&R licensed collectors' bound books. The application is designed to
    assist with record-keeping but is not a substitute for legal advice.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0


import enum
from datetime import date, datetime

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Enum as SAEnum,
    Float, ForeignKey, Integer, String, Text, func
)
from sqlalchemy.orm import DeclarativeBase, relationship


# ── Base Class ────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    """SQLAlchemy declarative base — all models inherit from this."""
    pass


# ── Enumerations ──────────────────────────────────────────────────────────────

class FirearmType(str, enum.Enum):
    """ATF-recognized firearm type classifications."""
    PISTOL     = "Pistol"
    REVOLVER   = "Revolver"
    RIFLE      = "Rifle"
    SHOTGUN    = "Shotgun"
    SBR        = "SBR"           # Short-Barreled Rifle (NFA)
    SBS        = "SBS"           # Short-Barreled Shotgun (NFA)
    MG         = "Machine Gun"   # NFA
    SUPPRESSOR = "Suppressor"    # NFA
    AOW        = "AOW"           # Any Other Weapon (NFA)
    OTHER      = "Other"


class AcquisitionType(str, enum.Enum):
    """How the firearm came into the collector's possession."""
    PURCHASE      = "Purchase"
    TRADE         = "Trade"
    TRANSFER      = "Transfer"
    CONSIGNMENT   = "Consignment"
    MANUFACTURED  = "Manufactured"
    OTHER         = "Other"


class DispositionType(str, enum.Enum):
    """How the firearm left the collector's possession."""
    SALE      = "Sale"
    TRADE     = "Trade"
    TRANSFER  = "Transfer"
    THEFT     = "Theft / Loss"
    DESTROYED = "Destroyed"
    OTHER     = "Other"


class TransferType(str, enum.Enum):
    """Whether a transfer involved an FFL dealer or a private individual."""
    FFL        = "FFL"
    INDIVIDUAL = "Individual"


# ── FFL / Licensee ────────────────────────────────────────────────────────────

class FFL(Base):
    """
    Licensed firearms dealers (FFLs) used as acquisition/disposition sources.

    Stores contact information, license details, and file attachments
    (e.g., scanned FFL licenses). Linked to Firearm records via foreign keys.
    """
    __tablename__ = "ffls"

    id             = Column(Integer, primary_key=True)
    business_name  = Column(String(200), nullable=False)
    ffl_number     = Column(String(50), unique=True, nullable=False)
    license_type   = Column(String(20))           # e.g. "01", "03", "07"
    contact_name   = Column(String(200))
    phone          = Column(String(30))
    email          = Column(String(200))
    address_line1  = Column(String(200))
    address_line2  = Column(String(200))
    city           = Column(String(100))
    state          = Column(String(2))
    zip_code       = Column(String(10))
    expiration_date = Column(Date)
    notes          = Column(Text)
    created_at     = Column(DateTime, default=datetime.utcnow)

    # Files attached to this FFL record (license scans, etc.)
    attachments  = relationship("Attachment", back_populates="ffl",
                                cascade="all, delete-orphan")

    # Firearms acquired from or disposed to this dealer
    acquisitions = relationship("Firearm", foreign_keys="Firearm.acquired_from_ffl_id",
                                back_populates="acquired_from_ffl")
    dispositions = relationship("Firearm", foreign_keys="Firearm.disposed_to_ffl_id",
                                back_populates="disposed_to_ffl")

    # Record of prior license numbers / expiration dates, newest first.
    license_history = relationship(
        "FFLLicenseHistory", back_populates="ffl",
        cascade="all, delete-orphan",
        order_by="desc(FFLLicenseHistory.changed_at)")


# ── Individual Person ─────────────────────────────────────────────────────────

class Individual(Base):
    """
    Private individuals involved in firearm transfers.

    Stores identification details required for ATF record-keeping during
    private party acquisitions and dispositions (name, address, DL info).
    """
    __tablename__ = "individuals"

    id            = Column(Integer, primary_key=True)
    first_name    = Column(String(100), nullable=False)
    last_name     = Column(String(100), nullable=False)
    middle_name   = Column(String(100))
    date_of_birth = Column(Date)
    phone         = Column(String(30))
    email         = Column(String(200))
    address_line1 = Column(String(200))
    address_line2 = Column(String(200))
    city          = Column(String(100))
    state         = Column(String(2))
    zip_code      = Column(String(10))
    dl_number     = Column(String(50))   # Driver's license number
    dl_state      = Column(String(2))    # Issuing state abbreviation
    dl_expiration = Column(Date)
    notes         = Column(Text)
    created_at    = Column(DateTime, default=datetime.utcnow)

    # Files attached to this individual (DL scans, etc.)
    attachments  = relationship("Attachment", back_populates="individual",
                                cascade="all, delete-orphan")

    # Firearms acquired from or disposed to this individual
    acquisitions = relationship("Firearm", foreign_keys="Firearm.acquired_from_individual_id",
                                back_populates="acquired_from_individual")
    dispositions = relationship("Firearm", foreign_keys="Firearm.disposed_to_individual_id",
                                back_populates="disposed_to_individual")


# ── Firearm ───────────────────────────────────────────────────────────────────

class Firearm(Base):
    """
    Main inventory record for a single firearm.

    Combines the ATF-required A&D bound book fields with extended physical
    details, condition/value tracking, NFA-specific fields, and C&R notes.
    The is_active flag is False once a disposition date is recorded.
    """
    __tablename__ = "firearms"

    id = Column(Integer, primary_key=True)

    # ── ATF Required Fields (27 CFR 478.125) ──────────────────────────────────

    # Sequential item number as it appears in the physical bound book
    item_number   = Column(String(20), unique=True, nullable=False)

    # Manufacturer and importer (importer required for foreign-made firearms)
    manufacturer  = Column(String(200), nullable=False)
    importer      = Column(String(200))

    # Core identification
    model         = Column(String(200), nullable=False)
    serial_number = Column(String(100), nullable=False)
    firearm_type  = Column(SAEnum(FirearmType), nullable=False)
    caliber_gauge = Column(String(50), nullable=False)

    # Acquisition details
    date_acquired              = Column(Date, nullable=False)
    acquisition_type           = Column(SAEnum(AcquisitionType),
                                        default=AcquisitionType.PURCHASE)
    acquired_from_ffl_id       = Column(Integer, ForeignKey("ffls.id"),       nullable=True)
    acquired_from_individual_id = Column(Integer, ForeignKey("individuals.id"), nullable=True)
    acquired_from_name         = Column(String(200))   # Free-text fallback
    acquired_from_address      = Column(String(400))   # ATF required address
    acquisition_price          = Column(Float)

    # Disposition details (null until the firearm leaves the collection)
    date_disposed              = Column(Date, nullable=True)
    disposition_type           = Column(SAEnum(DispositionType), nullable=True)
    disposed_to_ffl_id         = Column(Integer, ForeignKey("ffls.id"),       nullable=True)
    disposed_to_individual_id  = Column(Integer, ForeignKey("individuals.id"), nullable=True)
    disposed_to_name           = Column(String(200))
    disposed_to_address        = Column(String(400))
    # Required for a recipient without a license (27 CFR 478.125(f)). For a
    # linked individual, both default to the details on their own record.
    disposed_to_birth_date     = Column(Date, nullable=True)
    disposed_to_identification = Column(String(200))   # e.g. "Passport 123"
    disposition_price          = Column(Float, nullable=True)

    # Details of a linked dealer or individual as recorded for this
    # transaction, so later changes to their record don't alter the bound
    # book. Managed by app/parties.py; empty for an "Other" source/recipient.
    # *_how: "entry" (with the transaction), "startup" (copied later, for an
    # entry from before 1.13.0) or "edited" (corrected by hand).
    acquired_from_saved_name    = Column(String(300))
    acquired_from_saved_address = Column(String(700))
    acquired_from_saved_on      = Column(Date)
    acquired_from_saved_how     = Column(String(20))
    disposed_to_saved_name           = Column(String(300))
    disposed_to_saved_address        = Column(String(700))
    disposed_to_saved_birth_date     = Column(Date)
    disposed_to_saved_identification = Column(String(200))
    disposed_to_saved_on             = Column(Date)
    disposed_to_saved_how            = Column(String(20))

    # ── NFA-Specific Fields ───────────────────────────────────────────────────

    is_nfa            = Column(Boolean, default=False)
    nfa_transfer_type = Column(String(10))    # Form 1, Form 4, Form 3, etc.
    tax_stamp_date    = Column(Date, nullable=True)
    tax_stamp_amount  = Column(Float, nullable=True)   # Typically $200 or $5
    trust_name        = Column(String(200))            # If held in NFA trust

    # ── C&R Specific ──────────────────────────────────────────────────────────

    is_curio_relic      = Column(Boolean, default=False)
    cr_eligibility_note = Column(Text)   # Reason the firearm qualifies as C&R

    # ── Physical Details ──────────────────────────────────────────────────────

    country_of_manufacture = Column(String(100))
    barrel_length          = Column(String(20))   # inches
    overall_length         = Column(String(20))   # inches
    finish                 = Column(String(100))
    stock_grip             = Column(String(100))
    action                 = Column(String(100))  # Semi-auto, bolt, lever, etc.
    capacity               = Column(Integer)
    year_of_manufacture    = Column(String(10))

    # ── Condition & Value ─────────────────────────────────────────────────────

    condition       = Column(String(50))   # Excellent, VG, Good, Fair, Poor
    condition_notes = Column(Text)
    current_value   = Column(Float)
    last_valued_date = Column(Date)

    # ── Miscellaneous ─────────────────────────────────────────────────────────

    notes       = Column(Text)
    location    = Column(String(200))    # Physical storage location
    listing_url = Column(String(500))   # Auction or reference URL
    is_active   = Column(Boolean, default=True)   # False = disposed
    created_at  = Column(DateTime, default=datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # ── Relationships ─────────────────────────────────────────────────────────

    acquired_from_ffl        = relationship("FFL", foreign_keys=[acquired_from_ffl_id],
                                            back_populates="acquisitions")
    acquired_from_individual = relationship("Individual",
                                            foreign_keys=[acquired_from_individual_id],
                                            back_populates="acquisitions")
    disposed_to_ffl          = relationship("FFL", foreign_keys=[disposed_to_ffl_id],
                                            back_populates="dispositions")
    disposed_to_individual   = relationship("Individual",
                                            foreign_keys=[disposed_to_individual_id],
                                            back_populates="dispositions")
    attachments              = relationship("Attachment", back_populates="firearm",
                                            cascade="all, delete-orphan")


# ── Attachments ───────────────────────────────────────────────────────────────

class Attachment(Base):
    """
    File attachments linked to firearms, FFLs, or individuals.

    Files are stored on disk under UPLOAD_DIR using a UUID-based filename
    to prevent collisions and path traversal. Exactly one of firearm_id,
    ffl_id, or individual_id will be non-null for any given record.
    """
    __tablename__ = "attachments"

    id                = Column(Integer, primary_key=True)
    filename          = Column(String(300), nullable=False)       # UUID name on disk
    original_filename = Column(String(300), nullable=False)       # Name shown to user
    mime_type         = Column(String(100))
    file_size         = Column(Integer)                           # Bytes
    description       = Column(String(300))
    is_primary        = Column(Boolean, default=False)            # Primary image for reports/thumbnails
    uploaded_at       = Column(DateTime, default=datetime.utcnow)

    # Foreign keys — exactly one should be set per attachment
    firearm_id    = Column(Integer, ForeignKey("firearms.id"),    nullable=True)
    ffl_id        = Column(Integer, ForeignKey("ffls.id"),        nullable=True)
    individual_id = Column(Integer, ForeignKey("individuals.id"), nullable=True)

    # Back-references to parent records
    firearm    = relationship("Firearm",    back_populates="attachments")
    ffl        = relationship("FFL",        back_populates="attachments")
    individual = relationship("Individual", back_populates="attachments")


# ── User Accounts ─────────────────────────────────────────────────────────────


class FFLDirectory(Base):
    """ATF FFL directory entry imported from the monthly ATF bulk data file.

    The FFL number is reconstructed from the ATF's component fields:
    LIC_REGN-LIC_DIST-LIC_CNTY-LIC_TYPE-LIC_XPRDTE-LIC_SEQN.
    Used for auto-filling FFL dealer details when adding a new FFL record.
    """
    __tablename__ = "ffl_directory"

    id              = Column(Integer, primary_key=True, index=True)
    ffl_number      = Column(String(20), unique=True, index=True, nullable=False)
    license_name    = Column(String(200))
    business_name   = Column(String(200))
    premise_street  = Column(String(200))
    premise_city    = Column(String(100))
    premise_state   = Column(String(2))
    premise_zip     = Column(String(10))
    mail_street     = Column(String(200))
    mail_city       = Column(String(100))
    mail_state      = Column(String(2))
    mail_zip        = Column(String(10))
    phone           = Column(String(20))
    license_type    = Column(String(5))
    expiration_date = Column(String(10))
    imported_at     = Column(DateTime, default=func.now())


class FFLLicenseHistory(Base):
    """History of an FFL dealer's prior license numbers and expiration dates.

    A new row is recorded whenever an FFL record's license number or
    expiration date changes on edit (i.e. the dealer renewed), preserving the
    previous values so the full renewal chain is retained.
    """
    __tablename__ = "ffl_license_history"

    id                  = Column(Integer, primary_key=True)
    ffl_id              = Column(Integer, ForeignKey("ffls.id", ondelete="CASCADE"),
                                 index=True, nullable=False)
    old_ffl_number      = Column(String(50))
    old_expiration_date = Column(Date, nullable=True)
    changed_at          = Column(DateTime, default=datetime.utcnow)

    ffl = relationship("FFL", back_populates="license_history")


class User(Base):
    """
    Application user account.

    Roles:
        admin — Full access including user management and settings
        write — Can add/edit inventory, cannot manage users
        read  — Read-only access to all inventory data
    """
    __tablename__ = "users"

    id              = Column(Integer, primary_key=True)
    username        = Column(String(50), unique=True, nullable=False)
    hashed_password = Column(String(200), nullable=False)
    ffl_number      = Column(String(50))        # Collector's C&R FFL license number
    full_name       = Column(String(200))
    role            = Column(String(20), default="admin")   # admin | write | read

    # Address fields — used in report headers (A&D record, insurance report)
    address_line1   = Column(String(200))
    address_line2   = Column(String(200))
    city            = Column(String(100))
    state           = Column(String(2))
    zip_code        = Column(String(10))
    phone           = Column(String(30))

    # Expiration date of the collector's own C&R / FFL license
    license_expiration = Column(Date, nullable=True)

    # Session generation. Every login token records the value current when it
    # was issued; bumping it (password change or reset, role change, "sign out
    # everywhere") invalidates all of the user's existing sessions at once.
    # Nullable so the automatic schema update can add it; None counts as 0.
    token_version   = Column(Integer, nullable=True, default=0)

    created_at      = Column(DateTime, default=datetime.utcnow)

    # Prior license numbers / expiration dates for this user, newest first
    license_history = relationship(
        "UserLicenseHistory", back_populates="user",
        cascade="all, delete-orphan",
        order_by="desc(UserLicenseHistory.changed_at)")


class UserLicenseHistory(Base):
    """History of a user's own C&R / FFL license numbers and expirations.

    A row is recorded whenever the license number or expiration date on the
    user's profile changes (i.e. the license was renewed), preserving the
    previous values.
    """
    __tablename__ = "user_license_history"

    id                  = Column(Integer, primary_key=True)
    user_id             = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                                 index=True, nullable=False)
    old_ffl_number      = Column(String(50))
    old_expiration_date = Column(Date, nullable=True)
    changed_at          = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="license_history")


class AuditLog(Base):
    """Tamper-evident record of significant actions taken in the system.

    Each entry captures who did what, to which record, and when. Used to
    strengthen the ATF bound-book story (a clear trail of changes to A&D
    records) and to provide security visibility into logins and admin actions.

    Entries are append-only in normal use — there is no UI to edit or delete
    them. The table is included in database backups.
    """
    __tablename__ = "audit_log"

    id          = Column(Integer, primary_key=True, index=True)
    timestamp   = Column(DateTime, default=datetime.utcnow, index=True)
    username    = Column(String(50))      # who (username string, kept even if user later deleted)
    action      = Column(String(50))      # what: create | update | delete | login | login_failed | etc.
    entity_type = Column(String(50))      # firearm | ffl | individual | user | auth | backup | etc.
    entity_id   = Column(String(50))      # affected record id (string to allow non-int identifiers)
    detail      = Column(Text)            # human-readable summary of the change
    ip_address  = Column(String(50))      # client IP the action came from
