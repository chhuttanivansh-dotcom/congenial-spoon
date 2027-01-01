-- GHS Room Exchange System : MySQL schema
-- Run with:  flask --app app init-db      (or paste into MySQL Workbench and run)

CREATE DATABASE IF NOT EXISTS ghs_room_exchange
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ghs_room_exchange;

-- Students and admins (role decides what they can do)
CREATE TABLE IF NOT EXISTS users (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  name          VARCHAR(100) NOT NULL,
  email         VARCHAR(150) NOT NULL UNIQUE,
  phone         VARCHAR(20) NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  gender        ENUM('Male','Female','Other') NOT NULL,
  role          ENUM('student','admin') NOT NULL DEFAULT 'student',
  email_verified BOOLEAN NOT NULL DEFAULT FALSE,
  phone_verified BOOLEAN NOT NULL DEFAULT FALSE,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT chk_users_name_not_empty CHECK (CHAR_LENGTH(TRIM(name)) > 0),
  CONSTRAINT chk_users_email_not_empty CHECK (CHAR_LENGTH(TRIM(email)) > 0),
  CONSTRAINT chk_users_phone CHECK (phone IS NULL OR CHAR_LENGTH(TRIM(phone)) BETWEEN 7 AND 20),
  INDEX idx_users_role (role),
  INDEX idx_users_phone (phone)
) ENGINE=InnoDB;

-- One listing per student: the room they hold now + the room they want
CREATE TABLE IF NOT EXISTS listings (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  user_id          INT NOT NULL UNIQUE,
  hostel           VARCHAR(50) NOT NULL,
  block            VARCHAR(20) NOT NULL,
  room_number      VARCHAR(10) NOT NULL,
  room_type        VARCHAR(20) NOT NULL,
  want_hostel      VARCHAR(50) NULL,
  want_block       VARCHAR(20) NULL,
  want_room_number VARCHAR(10) NULL,
  want_room_type   VARCHAR(20) NULL,
  -- active = looking, locked = swap waiting for admin, swapped = done, withdrawn = not looking
  status           ENUM('active','locked','swapped','withdrawn') NOT NULL DEFAULT 'active',
  updated_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_listing_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT chk_listing_room CHECK (CHAR_LENGTH(TRIM(hostel)) > 0 AND CHAR_LENGTH(TRIM(block)) > 0
                                  AND CHAR_LENGTH(TRIM(room_number)) > 0 AND CHAR_LENGTH(TRIM(room_type)) > 0),
  CONSTRAINT chk_listing_status CHECK (status IN ('active','locked','swapped','withdrawn')),
  INDEX idx_listing_status_updated (status, updated_at),
  INDEX idx_listing_room_query (hostel, block, room_type, want_hostel, want_block, want_room_type)
) ENGINE=InnoDB;

-- Swap requests: student -> peer accepts -> admin approves -> rooms are exchanged
CREATE TABLE IF NOT EXISTS audit_events (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  event_type  VARCHAR(50) NOT NULL,
  user_id     INT NULL,
  details     VARCHAR(255) NULL,
  ip_address  VARCHAR(45) NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
  INDEX idx_audit_event_created (event_type, created_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS exchange_requests (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  requester_id   INT NOT NULL,
  target_id      INT NOT NULL,
  requester_room VARCHAR(120) NOT NULL,   -- room at the time of the request
  target_room    VARCHAR(120) NOT NULL,
  status         ENUM('pending_peer','pending_admin','approved',
                      'rejected_by_peer','rejected_by_admin','cancelled')
                 NOT NULL DEFAULT 'pending_peer',
  admin_id       INT NULL,
  admin_note     VARCHAR(255) NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_req_requester FOREIGN KEY (requester_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_req_target    FOREIGN KEY (target_id)    REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_req_admin     FOREIGN KEY (admin_id)     REFERENCES users(id) ON DELETE SET NULL,
  CONSTRAINT chk_req_not_same_student CHECK (requester_id <> target_id),
  CONSTRAINT chk_req_rooms CHECK (CHAR_LENGTH(TRIM(requester_room)) > 0 AND CHAR_LENGTH(TRIM(target_room)) > 0),
  CONSTRAINT chk_req_status CHECK (status IN ('pending_peer','pending_admin','approved',
                                            'rejected_by_peer','rejected_by_admin','cancelled')),
  INDEX idx_req_status (status),
  INDEX idx_req_requester_target (requester_id, target_id),
  INDEX idx_req_created_at (created_at)
) ENGINE=InnoDB;
