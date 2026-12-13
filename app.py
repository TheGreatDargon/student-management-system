from collections import defaultdict, deque

from flask import Flask, render_template, request, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from datetime import datetime, timezone, timedelta
from sqlalchemy import LargeBinary
import time
import bcrypt
import os
import pyotp
import qrcode
import base64
import io
from functools import wraps
from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes
from sqlalchemy.exc import SQLAlchemyError


app = Flask(__name__)
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri="memory://",
)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///students.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.secret_key = os.urandom(32)
db = SQLAlchemy(app)
log_file = "student-management.log"

# Session cookie settings
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = True

app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=15)
security_log_file = "student-management-security.log"
failed_attempts = defaultdict(list)

#encryption and decryption stufff
#encryption will make whatever is encrypted a byte thing
def encrypt(key: bytes, plaintext: bytes) -> bytes:
    print(f"Encryption key: {key}")
    print(f"Encryption data: {plaintext}")
    nonce = get_random_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    print(f"Encryption Returned: {nonce + ciphertext + tag}")
    return nonce + ciphertext + tag

def decrypt(key: bytes, data: bytes) -> bytes:
    #right now, all the types get past. The ISSUE is that at least one of these variables is different
    #from what they were in encode. we don't know which
    print(f"Decryption key: {key}")
    print(f"Decryption data: {(data)}")
    nonce, ciphertext, tag = data[:12], data[12:-16], data[-16:]
    print(f"nonce is type {type(nonce)}")
    print(f"ciphertext is type {type(ciphertext)}")
    print(f"tag is type {type(tag)}")
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    holdit = cipher.decrypt_and_verify(ciphertext, tag)
    return holdit

# Class Model
class Class(db.Model):
    __tablename__ = 'class'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)

# Student Model
class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    age = db.Column(db.Integer, nullable=False)
    date_of_birth = db.Column(db.String(10), nullable=False)
    gender = db.Column(db.String(10), nullable=False)
    street = db.Column(db.String(100), nullable=False)
    city = db.Column(db.String(50), nullable=False)
    region = db.Column(db.String(50), nullable=False)
    post_code = db.Column(db.String(10), nullable=False)
    country = db.Column(db.String(50), nullable=False)
    father_name = db.Column(db.String(100), nullable=False)
    father_number = db.Column(db.String(15), nullable=False)
    mother_name = db.Column(db.String(100), nullable=False)
    mother_number = db.Column(db.String(15), nullable=False)
    tuition = db.Column(db.Integer, nullable=False)
    total_credits = db.Column(db.Integer, nullable=False)
    class_id = db.Column(db.Integer, db.ForeignKey('class.id'), nullable=False)
    class_ = db.relationship('Class', backref='students')
    gpa = db.Column(db.LargeBinary) #nullable=False
    secret = db.Column(db.String(32))
    key = db.Column(db.String)

    def __init__(self, username, email, password, **kwargs):
        super().__init__(**kwargs)
        self.username = username
        self.email = email
        self.password = password
        if not self.secret:
            self.secret = pyotp.random_base32()

    def get_totp_uri(self):
        totp = pyotp.TOTP(self.secret)
        return totp.provisioning_uri(
            name=self.email, 
            issuer_name="student_management_system"
        )
    def verify_totp(self, code):
        return pyotp.TOTP(self.secret).verify(code)

# Staff Model
class Staff(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=False)
    secret = db.Column(db.String(32))

    def __init__(self, username, email, password, **kwargs):
        super().__init__(**kwargs)
        self.username = username
        self.email = email
        self.password = password

        if not self.secret:
            self.secret = pyotp.random_base32()

    def get_totp_uri(self):
        totp = pyotp.TOTP(self.secret)
        return totp.provisioning_uri(
            name=self.email, 
            issuer_name="student_management_system"
        )
    def verify_totp(self, code):
        return pyotp.TOTP(self.secret).verify(code)

# Useful for testing
def clear_log(log_file):
    with open(log_file, "w") as f:
        pass

def write_to_log(log_file, message):
    with open(log_file, "a") as f:
        f.write(f"{datetime.now(timezone.utc)}{message}\n")

# Create database and add sample classes
with app.app_context():
    db.create_all()
    if not Class.query.first():
        classes = [
            Class(name='Class 10A'),
            Class(name='Class 10B'),
            Class(name='Class 11A'),
            Class(name='Class 12A')
        ]
        db.session.bulk_save_objects(classes)
        db.session.commit()

@app.route('/')
def index():
    if 'user' not in session:
            return redirect(url_for('login'))
    if session.get('role') != 'staff':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login as staff first.', 'danger')
        return redirect(url_for('student_dashboard'))
        
    students = Student.query.all()
    print(students)
    rows = []
    for student in students:
        decrypted_gpa = decrypt(student.key, bytes(student.gpa)).decode("utf-8")
        print(student.name)
        rows.append({
            "id": student.id,
            "email": student.email,
            "username": student.username,
            "password": student.password,
            "age": student.age,
            "date_of_birth": student.date_of_birth,
            "gender": student.gender,
            "street": student.street,
            "city": student.city,
            "region": student.region,
            "post_code": student.post_code,
            "country": student.country,
            "father_name": student.father_name,
            "mother_name": student.mother_name,
            "father_number": student.father_number,
            "mother_number": student.mother_number,
            "tuition": student.tuition,
            "total_credits": student.total_credits,
            "class_id": student.class_id,
            "class_": student.class_,
            "name": student.name,
            "gpa": decrypted_gpa,
        })
    return render_template("table.html", students=rows)
        
    
    return render_template('table.html', students=students)

#Checks last time a user was active and logs them out if they have been idle for too long
IDLE_TIMEOUT_SECONDS = 15 * 60  # 15 minutes
@app.before_request
def enforce_session_idle_timeout():
    if 'user' not in session:
        return

    now = datetime.now(timezone.utc).timestamp()
    last_active = session.get('last_active')

    if last_active is None or (now - last_active) > IDLE_TIMEOUT_SECONDS:
        user = session.get('user')
        session.clear()
        if user:
            write_to_log(f"[SESSION EXPIRED] USER: {user} due to inactivity. Page: '{request.path}'")
        flash('Your session expired due to inactivity. Please log in again.', 'warning')
        return redirect(url_for('login'))

    session['last_active'] = now
    session.modified = True

# Checks if user is logged in
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session or 'role' not in session:
            write_to_log(
                f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '{request.path}'"
            )
            flash('Please log in first.', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)

    return decorated_function

# Checks if user has the required role(s)
def role_required(*allowed_roles):
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated_function(*args, **kwargs):
            if session.get('role') not in allowed_roles:
                write_to_log(
                    f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} "
                    f"(role={session.get('role')}) Page: '{request.path}'"
                )
                if session.get('role') == 'student':
                    flash('Staff access required.', 'danger')
                    return redirect(url_for('student_dashboard'))
                flash('Please log in with an authorized account.', 'danger')
                return redirect(url_for('login'))
            return f(*args, **kwargs)

        return decorated_function

    return decorator

@app.route('/student_dashboard')
def student_dashboard():
    if 'user' not in session:
        return redirect(url_for('login'))
    if session.get('role') != 'student':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: 'student_dashboard'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login as a student first.', 'danger')
        return redirect(url_for('login'))

    student = Student.query.filter_by(username=session['user']).first()
    if not student:
        session.clear()
        flash('Student record not found. Please log in again.', 'danger')
        return redirect(url_for('login'))
        
    student = Student.query.filter_by(username=session['user']).first()
    return render_template('student_dashboard.html', student=student)

@app.route('/auth', methods=['GET', 'POST'])
def authenticate():
    pending_id = session.get('pending_user_id')
    pending_role = session.get('pending_role')
    if not pending_id or pending_role not in ('staff', 'student'):
        return redirect(url_for('login'))

    user = (
        Staff.query.get(pending_id)
        if pending_role == 'staff'
        else Student.query.get(pending_id)
    )
    if user is None:
        session.pop('pending_user_id', None)
        session.pop('pending_role', None)
        return redirect(url_for('login'))

    if request.method == 'GET':
        uri = user.get_totp_uri()
        qr = qrcode.make(uri)
        buffered = io.BytesIO()
        qr.save(buffered, format='PNG')
        qr_base64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
        return render_template('auth.html', qr=qr_base64)

    code = request.form.get('code', '').strip()
    if code and user.verify_totp(code):
        session.pop('pending_user_id', None)
        session.pop('pending_role', None)

        session.permanent = True

        session['user'] = user.username
        session['user_id'] = user.id
        session['role'] = pending_role
        session['last_active'] = datetime.now(timezone.utc).timestamp()

        write_to_log(log_file, f"[LOGIN SUCCESS] {user.username} ({pending_role}) successfully logged in. Page: '/auth'")
        flash('Login successful!', 'success')
        return redirect(url_for('index' if pending_role == 'staff' else 'student_dashboard'))

    if not user.verify_totp(code):
        uri = user.get_totp_uri()
        qr = qrcode.make(uri)
        buffered = io.BytesIO()
        qr.save(buffered, format='PNG')
        qr_base64 = base64.b64encode(buffered.getvalue()).decode('utf-8')
        write_to_log(log_file, f"[LOGIN FAILURE] {user.username} Incorrect authentication code. Page: '/auth'")
        record_failed_attempt(user.username, "LOGIN_FAILURE")
        flash('Invalid authentication code.', 'danger')
        return render_template('auth.html', qr=qr_base64)
    
    write_to_log(log_file, f"[LOGIN FAILURE] {user.username} Unable to determine what caused the failure. Page: '/auth'")
    flash('Failed to Login, please try again.', 'danger')
    return render_template('auth.html')

@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password'].encode('utf-8')

        staff = Staff.query.filter_by(username=username).first()
        student = Student.query.filter_by(username=username).first()

        if staff and bcrypt.checkpw(password, staff.password):
            session['pending_user_id'] = staff.id
            session['pending_role'] = 'staff'
            return redirect(url_for('authenticate'))

        elif student and bcrypt.checkpw(password, student.password):
            session['pending_user_id'] = student.id
            session['pending_role'] = 'student'
            return redirect(url_for('authenticate'))

        else:
            write_to_log(log_file, f"[LOGIN FAILURE] {username} Invalid username or password. Page: '/login'")
            flash('Invalid username or password.', 'danger')
            record_failed_attempt(username, "LOGIN_FAILURE")

    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']
        confirm_password = request.form['confirm_password']

        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return render_template('register.html')
        
        hashed_password = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
        new_staff = Staff(username=username, email=email, password=hashed_password)
        try:
            db.session.add(new_staff)
            db.session.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
        except:
            db.session.rollback()
            flash('Username or email already exists.', 'danger')
    return render_template('register.html')

@app.route('/logout')
def logout():
    user = session.get('user')
    role = session.get('role')
    session.clear()
    if user:
        write_to_log(log_file, f"[LOGOUT] {user} ({role}) logged out.")
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))


@app.route('/add_student', methods=['GET', 'POST'])
@role_required('staff')
def add_student():
    if 'user' not in session or session.get('role') != 'staff':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/add_student'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login first.', 'danger')
        return redirect(url_for('login'))
    if request.method == 'POST':
        try:
            #when we create an account, generate, assign, and store a key to that.
            key = get_random_bytes(32)
            new_student = Student(
                username=request.form['username'],
                email=request.form['email'],
                password=bcrypt.hashpw(request.form['password'].encode('utf-8'), bcrypt.gensalt()),
                name=request.form['name'],
                age=int(request.form['age']),
                date_of_birth=request.form['dateOfBirth'],
                gender=request.form['gender'],
                street=request.form['street'],
                city=request.form['city'],
                region=request.form['region'],
                post_code=request.form['postCode'],
                country=request.form['country'],
                father_name=request.form['fatherName'],
                father_number=request.form['fatherNumber'],
                mother_name=request.form['motherName'],
                mother_number=request.form['motherNumber'],
                tuition=request.form['tuition'],
                total_credits=request.form['total_credits'],
                class_id=int(request.form['class_id']),
                gpa = encrypt(key, request.form['gpa'].encode()),
                key = key
            )
            db.session.add(new_student)
            db.session.commit()
            flash('Student added successfully!', 'success')
            return redirect(url_for('index'))
        except ValueError:
            flash('Invalid input. Please check the data.', 'danger')
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"Error type: {type(e).__name__}")
            print(f"DBAPI error: {e.orig}")
            flash('Error adding student. Ensure all fields are valid.', 'danger')
        except:
            print()
            db.session.rollback()
            flash('Error adding student. Ensure all fields are valid.', 'danger')
    classes = Class.query.all()
    return render_template('form.html', classes=classes)

@app.route('/edit/<int:id>', methods=['GET', 'POST'])
@role_required('staff')
def edit_student(id):
    if 'user' not in session or session.get('role') != 'staff':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/edit/{id}'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login first.', 'danger')
        return redirect(url_for('login'))
    student = Student.query.get_or_404(id)
    if request.method == 'POST':
        try:
            student.name = request.form['name']
            student.email = request.form['email']
            student.age = int(request.form['age'])
            student.date_of_birth = request.form['dateOfBirth']
            student.gender = request.form['gender']
            student.street = request.form['street']
            student.city = request.form['city']
            student.region = request.form['region']
            student.post_code = request.form['postCode']
            student.country = request.form['country']
            student.father_name = request.form['fatherName']
            student.father_number = request.form['fatherNumber']
            student.mother_name = request.form['motherName']
            student.mother_number = request.form['motherNumber']
            student.tuition = int(request.form['tuition'])
            student.total_credits = int(request.form['total_credits'])
            #gpa here will likely need to be edited. Later gavin problem.
            student.gpa = LargeBinary(request.form['gpa'])
            student.class_id = int(request.form['class_id'])
            db.session.commit()
            flash('Student updated successfully!', 'success')
            return redirect(url_for('index'))
        except ValueError:
            flash('Invalid input. Please check the data.', 'danger')
        except:
            db.session.rollback()
            flash('Error updating student.', 'danger')
    classes = Class.query.all()
    return render_template('update.html', datas=student, classes=classes)

EDITABLE_FIELDS = {
    'street': 'street', 'city': 'city', 'region': 'region',
    'post_code': 'postCode', 'country': 'country',
    'father_name': 'fatherName', 'father_number': 'fatherNumber',
    'mother_name': 'motherName', 'mother_number': 'motherNumber',
}

@app.route('/edit_profile', methods=['GET', 'POST'])
@role_required('student')
def edit_profile():
    if 'user' not in session or session.get('role') != 'student':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/edit_profile'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login as a student first.', 'danger')
        return redirect(url_for('login'))

    student = Student.query.filter_by(username=session['user']).first_or_404()

    if request.method == 'POST':
        try:
            old_values = {attr: getattr(student, attr) for attr in EDITABLE_FIELDS}
            # 3. Update only student-editable fields
            student.street = request.form['street']
            student.city = request.form['city']
            student.region = request.form['region']
            student.post_code = request.form['postCode']
            student.country = request.form['country']
            student.father_name = request.form['fatherName']
            student.father_number = request.form['fatherNumber']
            student.mother_name = request.form['motherName']
            student.mother_number = request.form['motherNumber']

            for attr, form_key in EDITABLE_FIELDS.items():
                setattr(student, attr, request.form[form_key])

            password_changed = False
            new_password = request.form.get('password')
            if new_password:
                student.password = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt())
                password_changed = True

            differences = {
                attr: (old_values[attr], getattr(student, attr))
                for attr in EDITABLE_FIELDS
                if old_values[attr] != getattr(student, attr)
            }

            db.session.commit()

            if password_changed:
                differences['password'] = 'changed'
            write_to_log(log_file, f"{student.username} [STUDENT UPDATE] {differences}")
            flash('Profile updated successfully!', 'success')
            return redirect(url_for('student_dashboard'))
        except Exception as e:
            db.session.rollback()
            write_to_log(log_file, f"[STUDENT UPDATE ERROR] {session.get('user')} {e!r}")
            flash('Error updating profile. Please try again.', 'danger')

    return render_template('edit_profile.html', student=student)

@app.route('/delete/<int:id>', methods=['POST'])
@role_required('staff')
def delete_student(id):
    if 'user' not in session or session.get('role') != 'staff':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/delete/{id}'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login first.', 'danger')
        return redirect(url_for('login'))
    student = Student.query.get_or_404(id)
    try:
        db.session.delete(student)
        db.session.commit()
        flash('Student deleted successfully!', 'success')
    except:
        db.session.rollback()
        flash('Error deleting student.', 'danger')
    return redirect(url_for('index'))

@app.route('/search', methods=['POST'])
@role_required('staff')
def search_student():
    if 'user' not in session or session.get('role') != 'staff':
        write_to_log(log_file, f"[UNAUTHORIZED ACCESS ATTEMPT] USER: {session.get('user')} Page: '/search'")
        record_failed_attempt(session.get('user'), "UNAUTHORIZED_ACCESS_ATTEMPT")
        flash('Please login first.', 'danger')
        return redirect(url_for('login'))
    search_id = request.form['search_id']
    try:
        student = Student.query.filter_by(id=int(search_id)).all()
        if student:
            return render_template('table.html', students=student)
        else:
            flash('No student found with that ID.', 'danger')
    except ValueError:
        flash('Please enter a valid ID.', 'danger')
    return redirect(url_for('index'))

def record_failed_attempt(user: str, failure_type: str):
    now_seconds = time.time()
    key = (user, failure_type)
    
    recent_attempts = []
    for attempt in failed_attempts[key]:
        attempt_age_in_seconds = now_seconds - attempt["timestamp"]
        if attempt_age_in_seconds <= 600:
            recent_attempts.append(attempt)

    recent_attempts.append({
        "timestamp": now_seconds,
        "type": failure_type
        #"ip": request.remote_addr
    })
    failed_attempts[key] = recent_attempts
    if len(recent_attempts) >= 5:
        write_to_log(security_log_file, 
            f"SECURITY ALERT: '{user}' hit {len(recent_attempts)} failed {failure_type}"
        )

if __name__ == '__main__':
    app.run(debug=True)