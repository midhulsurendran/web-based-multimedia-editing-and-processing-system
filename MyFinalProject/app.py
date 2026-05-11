import sqlite3
import os
import time
import math
import io
import numpy as np
from PIL import Image, ImageFilter, ImageEnhance, ImageOps, ImageDraw, ImageFont
from flask import Flask, render_template, request, redirect, session, url_for
from werkzeug.utils import secure_filename

# --- SAFE IMPORTS ---
try:
    from moviepy.editor import VideoFileClip, AudioFileClip, vfx, CompositeAudioClip, concatenate_videoclips, concatenate_audioclips, ImageClip, CompositeVideoClip
except ImportError as e:
    print(f"⚠️ MoviePy Error: {e}")

try:
    from moviepy.audio.fx.all import audio_fadein, audio_fadeout, volumex
except ImportError:
    audio_fadein, audio_fadeout, volumex = None, None, None

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    import img2pdf
except ImportError:
    img2pdf = None

app = Flask(__name__)
app.secret_key = 'super_secret_key'
app.config['UPLOAD_FOLDER'] = 'static/uploads'

if not os.path.exists(app.config['UPLOAD_FOLDER']):
    os.makedirs(app.config['UPLOAD_FOLDER'])

# --- DB SETUP ---
def get_db_connection():
    conn = sqlite3.connect('multimedia.db', timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = sqlite3.connect('multimedia.db')
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT DEFAULT 'user', is_blocked INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    
    # Safely handle the has_agreed column
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN has_agreed INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass
        
    cursor.execute('''CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, rating INTEGER, comment TEXT, date TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS user_files (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, filename TEXT, operation_type TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(user_id) REFERENCES users(user_id))''')
    
    cursor.execute("SELECT * FROM users WHERE username = 'admin'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO users (username, email, password_hash, role, has_agreed) VALUES (?, ?, ?, ?, ?)", ('admin', 'admin@media.com', 'admin123', 'admin', 1))
        
    conn.commit()
    conn.close()

init_db()

# --- HELPERS ---
def log_file_history(filename, operation):
    if 'user_id' in session:
        conn = get_db_connection()
        conn.execute('INSERT INTO user_files (user_id, filename, operation_type) VALUES (?, ?, ?)', (session['user_id'], filename, operation))
        conn.commit()
        conn.close()

def render_error_page(title, message):
    return f"""<!DOCTYPE html><html><head><link href="https://fonts.googleapis.com/css2?family=Poppins:wght@300;500;700&display=swap" rel="stylesheet"></head><body style="background: radial-gradient(circle, #2d3436, #000000); color: white; font-family: 'Poppins', sans-serif; height: 100vh; display: flex; flex-direction: column; justify-content: center; align-items: center; margin: 0;"><div style="text-align: center; padding: 40px; background: rgba(255,255,255,0.05); border-radius: 20px; border: 1px solid rgba(255,255,255,0.1); backdrop-filter: blur(10px); box-shadow: 0 10px 30px rgba(0,0,0,0.5);"><h1 style="color: #ff7675; font-size: 3rem; margin: 0;">{title}</h1><h2 style="color: #dfe6e9; margin-top: 10px;">{message}</h2><p style="color:#aaa;">Check console for details.</p><a href="/dashboard" style="display: inline-block; background: #00cec9; color: black; padding: 12px 25px; border-radius: 30px; text-decoration: none; font-weight: bold; margin-top: 25px; transition: 0.3s;">Try Again ↺</a></div></body></html>"""

def auto_cleanup():
    folder = app.config['UPLOAD_FOLDER']
    now = time.time()
    for f in os.listdir(folder):
        try:
            if now - os.path.getmtime(os.path.join(folder, f)) > 25200: os.remove(os.path.join(folder, f))
        except: pass

def create_collage(image_list):
    count = len(image_list)
    if count == 0: return None
    tile_w, tile_h = 800, 800
    if count == 2: cols, rows = 2, 1
    elif count == 3: cols, rows = 3, 1
    elif count == 4: cols, rows = 2, 2
    elif count == 5: cols, rows = 3, 2
    elif count == 6: cols, rows = 3, 2
    elif count == 8: cols, rows = 4, 2
    else: cols, rows = int(math.ceil(math.sqrt(count))), int(math.ceil(count / int(math.ceil(math.sqrt(count)))))
    bg_w, bg_h = cols * tile_w, rows * tile_h
    canvas = Image.new('RGB', (bg_w, bg_h), (20, 20, 20))
    for idx, img in enumerate(image_list):
        ir = img.width / img.height
        tr = tile_w / tile_h
        if ir > tr:
            nh = tile_h; nw = int(nh * ir); img = img.resize((nw, nh), Image.LANCZOS)
            l = (nw - tile_w) // 2; img = img.crop((l, 0, l + tile_w, tile_h))
        else:
            nw = tile_w; nh = int(nw / ir); img = img.resize((nw, nh), Image.LANCZOS)
            t = (nh - tile_h) // 2; img = img.crop((0, t, tile_w, t + tile_h))
        r, c = idx // cols, idx % cols
        x, y = c * tile_w, r * tile_h
        if count == 5 and idx >= 3: x += (tile_w // 2)
        canvas.paste(img, (x, y))
    return canvas

def add_guest_watermark(img):
    draw = ImageDraw.Draw(img)
    try: font = ImageFont.truetype("arial.ttf", int(img.width * 0.05))
    except: font = ImageFont.load_default()
    draw.text((22, 22), "MediaPro AI", font=font, fill="black")
    draw.text((20, 20), "MediaPro AI", font=font, fill="#00cec9")
    return img

def add_video_watermark(clip):
    w, h = clip.size
    img = Image.new('RGBA', (w, h), (0,0,0,0))
    img = add_guest_watermark(img)
    watermark = ImageClip(np.array(img)).set_duration(clip.duration)
    return CompositeVideoClip([clip, watermark])

# --- ROUTES ---
@app.route('/')
def home(): auto_cleanup(); return render_template('landing.html')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session: session['guest'] = True
    user_type = 'registered' if 'user_id' in session else 'guest'
    stats = {'total': 0, 'last_op': 'New User'}
    if user_type == 'registered':
        conn = get_db_connection()
        stats['total'] = conn.execute('SELECT COUNT(*) FROM user_files WHERE user_id = ?', (session['user_id'],)).fetchone()[0]
        last = conn.execute('SELECT operation_type FROM user_files WHERE user_id = ? ORDER BY created_at DESC LIMIT 1', (session['user_id'],)).fetchone()
        conn.close()
        if last: stats['last_op'] = last[0]
    return render_template('dashboard.html', user_type=user_type, stats=stats)

@app.route('/history')
def history():
    if 'user_id' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    user_history = conn.execute('SELECT * FROM user_files WHERE user_id = ? ORDER BY created_at DESC', (session['user_id'],)).fetchall()
    conn.close()
    return render_template('history.html', user_history=user_history)

@app.route('/view_history/<filename>')
def view_history(filename):
    if 'user_id' not in session: return redirect(url_for('login'))
    return render_template('output.html', filename=filename, from_history=True, hide_chain=True, creation_time=time.time())

# --- LOGIN ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        identifier = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE (username = ? OR email = ?) AND password_hash = ?', (identifier, identifier, password)).fetchone()
        conn.close()
        
        if user:
            if user['is_blocked']: return render_template('login.html', error="🚫 Account Blocked by Admin!")
            
            session.pop('guest', None)
            session['user_id'] = user['user_id']
            session['role'] = user['role']
            session['username'] = user['username']
            
            if user['role'] == 'admin':
                return redirect(url_for('admin_panel'))
            return redirect(url_for('dashboard'))
        else: 
            return render_template('login.html', error="Invalid Credentials")
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        user = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        pw = request.form.get('password', '').strip()
        
        if not user or not email or not pw:
            return render_template('register.html', error="Please fill out all fields.")

        conn = get_db_connection()
        try:
            existing_user = conn.execute('SELECT * FROM users WHERE email = ? OR username = ?', (email, user)).fetchone()
            if existing_user:
                conn.close()
                return render_template('register.html', error="Username or Email is already taken!")
            
            # Record that they agreed (since the HTML form forces the checkbox to be checked)
            conn.execute('INSERT INTO users (username, email, password_hash, has_agreed) VALUES (?, ?, ?, 1)', (user, email, pw))
            conn.commit()
        except Exception as e:
            print(f"DB Error: {e}")
            conn.close()
            return render_template('register.html', error="Server error occurred.")
            
        conn.close()
        return redirect(url_for('login'))
        
    return render_template('register.html')

@app.route('/forgot_password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        if 'username' in request.form and 'email' not in request.form: return redirect(url_for('login'))
        email = request.form.get('email', '').strip()
        new_pass = request.form.get('new_password', '').strip()
        if not email or not new_pass: return render_template('forgot_password.html', error="Please fill all fields")
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE email = ?', (email,)).fetchone()
        if user:
            conn.execute('UPDATE users SET password_hash = ? WHERE email = ?', (new_pass, email)); conn.commit(); conn.close()
            return redirect(url_for('login'))
        else:
            conn.close(); return render_template('forgot_password.html', error="Email not found.")
    return render_template('forgot_password.html')

@app.route('/logout')
def logout(): session.clear(); return redirect(url_for('home'))

@app.route('/edit_again/<filename>')
def edit_again(filename):
    if 'user_id' not in session: session['guest'] = True
    user_type = 'registered' if 'user_id' in session else 'guest'
    stats = {'total': 0, 'last_op': 'New User'}
    if user_type == 'registered':
        conn = get_db_connection()
        stats['total'] = conn.execute('SELECT COUNT(*) FROM user_files WHERE user_id = ?', (session['user_id'],)).fetchone()[0]
        last = conn.execute('SELECT operation_type FROM user_files WHERE user_id = ? ORDER BY created_at DESC LIMIT 1', (session['user_id'],)).fetchone()
        conn.close()
        if last: stats['last_op'] = last[0]
    return render_template('dashboard.html', user_type=user_type, filename=filename, stats=stats)

@app.route('/download_instagram', methods=['GET', 'POST'])
def download_instagram():
    if request.method == 'GET': return redirect(url_for('dashboard'))
    if not yt_dlp: return render_error_page("System Error", "yt-dlp missing.")
    url = request.form['url']
    if "instagram.com" not in url: return render_error_page("Invalid URL", "Paste Instagram URL.")
    try:
        ts = int(time.time()); fname = f"insta_{ts}"
        with yt_dlp.YoutubeDL({'format':'best', 'outtmpl':os.path.join(app.config['UPLOAD_FOLDER'], fname+'.%(ext)s'), 'quiet':True}) as ydl: ydl.download([url])
        for f in os.listdir(app.config['UPLOAD_FOLDER']):
            if f.startswith(fname): return render_template('output.html', filename=f, hide_chain=True, creation_time=time.time())
        return render_error_page("Error", "Download failed.")
    except Exception as e: return render_error_page("Error", str(e))

@app.route('/convert_url', methods=['GET', 'POST'])
def convert_url():
    if request.method == 'GET': return redirect(url_for('dashboard'))
    if not yt_dlp: return render_error_page("System Error", "yt-dlp missing.")
    try:
        ts = int(time.time()); fname = f"audio_{ts}"
        with yt_dlp.YoutubeDL({'format':'bestaudio/best', 'outtmpl':os.path.join(app.config['UPLOAD_FOLDER'], fname+'.%(ext)s'), 'quiet':True}) as ydl: ydl.download([request.form['url']])
        for f in os.listdir(app.config['UPLOAD_FOLDER']):
            if f.startswith(fname): return render_template('output.html', filename=f, hide_chain=True, creation_time=time.time())
        return render_error_page("Error", "Extraction failed.")
    except Exception as e: return render_error_page("Error", str(e))

@app.route('/process_media', methods=['POST'])
def process_media():
    try:
        file = request.files.get('file')
        prev_filename = request.form.get('previous_filename')
        
        # --- PATH SANITIZATION ---
        if file and file.filename != '':
            filename = secure_filename(file.filename)
            filepath = os.path.abspath(os.path.join(app.config['UPLOAD_FOLDER'], filename)).replace("\\", "/")
            file.save(filepath)
        elif prev_filename:
            filename = prev_filename
            filepath = os.path.abspath(os.path.join(app.config['UPLOAD_FOLDER'], filename)).replace("\\", "/")
        else: return render_error_page("Missing File", "No file selected.")

        op = request.form.get('operation')
        base, ext = os.path.splitext(filename)
        clean_base = base.replace('edited_', '').split('_t')[0] 
        new_filename = f"edited_{clean_base}_t{int(time.time())}{ext}"
        output_path = os.path.abspath(os.path.join(app.config['UPLOAD_FOLDER'], new_filename)).replace("\\", "/")

        if session.get('guest'):
            guest_allowed = ['crop_1_1', 'crop_4_5', 'crop_16_9', 'crop_9_16', 'crop_3_2', 'crop_2_3', 'crop_4_3', 'crop_3_4', 'crop_5_4', 
                             'crop_191_100', 'resize_web', 'resize_50', 'grayscale', 'blur', 'invert', 
                             'trim', 'speed', 'audio_remove', 'rotate_90', 'rotate_270', 'rotate_180', 
                             'trim_audio', 'volume_up', 'audio_fade_out']
            if op not in guest_allowed: return render_error_page("Access Denied", "Premium Feature.")
            if op == 'speed': 
                try: 
                    if float(request.form.get('speed_value')) < 1.0: return render_error_page("Access Denied", "Slow Mo is Premium") 
                except: pass

        # === IMAGE OPERATIONS ===
        if ext.lower() in ['.jpg', '.jpeg', '.png', '.webp']:
            img = Image.open(filepath)
            if img.mode != 'RGB': img = img.convert('RGB')
            
            if op == 'pdf':
                if not img2pdf: return render_error_page("Library Missing", "Server missing img2pdf")
                temp = os.path.join(app.config['UPLOAD_FOLDER'], f"t_{int(time.time())}.jpg")
                img.save(temp, "JPEG")
                pdf_filename = new_filename.rsplit('.', 1)[0] + '.pdf'
                pdf_path = os.path.join(app.config['UPLOAD_FOLDER'], pdf_filename)
                with open(pdf_path, "wb") as f: f.write(img2pdf.convert(temp))
                os.remove(temp)
                return render_template('output.html', filename=pdf_filename, creation_time=time.time())

            elif op == 'watermark':
                logo = Image.open(request.files['watermark_file']).convert("RGBA")
                w = int(img.width * 0.15); logo = logo.resize((w, int(logo.height * (w/logo.width))))
                img.paste(logo, (img.width - w - 20, img.height - logo.height - 20), logo)
            elif op == 'collage':
                imgs = [img] 
                for i in range(2, 9):
                    f = request.files.get(f'collage_file_{i}')
                    if f and f.filename != '': imgs.append(Image.open(f).convert('RGB'))
                if len(imgs) > 1: img = create_collage(imgs)
            elif op == 'add_text':
                draw = ImageDraw.Draw(img)
                try: font = ImageFont.truetype("arial.ttf", int(request.form.get('text_size', 40)))
                except: font = ImageFont.load_default()
                draw.text((int(request.form.get('text_x', 10)), int(request.form.get('text_y', 10))), request.form.get('text_content', ''), fill=request.form.get('text_color', 'white'), font=font)
            elif op == 'resize_web': img = img.resize((800, 600))
            elif op == 'resize_50': img = img.resize((img.width//2, img.height//2))
            elif op == 'resize_hd': img = img.resize((1920, 1080))
            elif op == 'resize_4k': img = img.resize((3840, 2160))
            elif op == 'grayscale': img = img.convert('L')
            elif op == 'blur': img = img.filter(ImageFilter.GaussianBlur(5))
            elif op == 'invert': img = ImageOps.invert(img)
            elif op == 'enhance_color': img = ImageEnhance.Color(img).enhance(1.5)
            elif op == 'ai_enhance': img = ImageEnhance.Sharpness(ImageEnhance.Contrast(img).enhance(1.3)).enhance(1.5)
            elif op == 'expand': img = ImageOps.expand(img, border=50, fill='black')
            elif op.startswith('crop_'):
                w, h = img.size
                ratios = {'crop_1_1':1, 'crop_4_5':0.8, 'crop_16_9':1.77, 'crop_9_16':0.5625, 'crop_191_100':1.91, 'crop_2_3':0.66, 'crop_3_4':0.75, 'crop_4_3':1.33, 'crop_5_4':1.25}
                t = ratios.get(op, 1); curr = w/h
                if curr > t: nw = int(h*t); off = (w-nw)//2; img = img.crop((off, 0, off+nw, h))
                else: nh = int(w/t); off = (h-nh)//2; img = img.crop((0, off, w, off+nh))
            if session.get('guest'): img = add_guest_watermark(img)
            img.save(output_path)

        # === VIDEO OPERATIONS ===
        elif ext.lower() in ['.mp4', '.mov', '.avi']:
            clip = VideoFileClip(filepath)
            
            if op == 'video_gif':
                new_filename = clean_base + ".gif"
                clip.subclip(0, min(5, clip.duration)).write_gif(os.path.join(app.config['UPLOAD_FOLDER'], new_filename), fps=10, logger=None)
                return render_template('output.html', filename=new_filename, creation_time=time.time())
            elif op == 'extract_frame':
                new_filename = clean_base + "_thumb.jpg"
                clip.save_frame(os.path.join(app.config['UPLOAD_FOLDER'], new_filename), t=1.0)
                return render_template('output.html', filename=new_filename, creation_time=time.time())
            elif op == 'trim': clip = clip.subclip(float(request.form.get('trim_start', 0)), float(request.form.get('trim_end', 5)))
            elif op == 'speed': clip = clip.speedx(float(request.form.get('speed_value', 2.0)))
            elif op == 'rotate_90': clip = clip.rotate(90)
            elif op == 'rotate_180': clip = clip.rotate(180)
            elif op == 'rotate_270': clip = clip.rotate(270)
            elif op == 'audio_remove': clip = clip.without_audio()
            elif op == 'fade_in': clip = clip.fx(vfx.fadein, 2)
            elif op == 'fade_out': clip = clip.fx(vfx.fadeout, 2)
            elif op == 'add_audio':
                aud = request.files.get('audio_file')
                if aud: a_path = os.path.join(app.config['UPLOAD_FOLDER'], secure_filename(aud.filename)); aud.save(a_path); clip = clip.set_audio(AudioFileClip(a_path).subclip(0, clip.duration))
            elif op == 'merge_videos':
                m_file = request.files.get('merge_file')
                if m_file: m_path = os.path.join(app.config['UPLOAD_FOLDER'], secure_filename(m_file.filename)); m_file.save(m_path); clip = concatenate_videoclips([clip, VideoFileClip(m_path)], method="compose")
            elif op == 'crop_portrait':
                w, h = clip.size; tw = int(h * 9/16)
                if w > tw: clip = clip.crop(x1=(w-tw)//2, width=tw, height=h)

            if session.get('guest'): clip = add_video_watermark(clip)
            
            temp_aud_path = os.path.abspath(os.path.join(app.config['UPLOAD_FOLDER'], f"t_aud_{int(time.time())}.m4a")).replace("\\", "/")
            if clip.audio is None:
                clip.write_videofile(output_path, codec='libx264', audio=False, preset='ultrafast', threads=1, logger=None)
            else:
                clip.write_videofile(output_path, codec='libx264', audio_codec='aac', preset='ultrafast', temp_audiofile=temp_aud_path, remove_temp=False, threads=1, logger=None)
            clip.close()

        # === AUDIO OPERATIONS ===
        elif ext.lower() in ['.mp3', '.wav']:
            clip = AudioFileClip(filepath)
            if op == 'join_audio':
                aud2 = request.files.get('audio_join_file')
                if aud2: a2_path = os.path.join(app.config['UPLOAD_FOLDER'], secure_filename(aud2.filename)); aud2.save(a2_path); clip = concatenate_audioclips([clip, AudioFileClip(a2_path)])
            elif op == 'trim_audio': clip = clip.subclip(float(request.form.get('trim_audio_start', 0)), float(request.form.get('trim_audio_end', 30)))
            elif op == 'volume_up' and volumex: clip = clip.fx(volumex, 1.5)
            elif op == 'audio_fade_in' and audio_fadein: clip = clip.fx(audio_fadein, 3)
            elif op == 'audio_fade_out' and audio_fadeout: clip = clip.fx(audio_fadeout, 3)
            clip.write_audiofile(output_path, logger=None)
            clip.close()

        log_file_history(new_filename, f'{ext}: {op}')
        return render_template('output.html', filename=new_filename, creation_time=time.time())

    except Exception as e:
        print(f"ERROR: {e}")
        return render_error_page("Processing Failed", str(e))

@app.route('/submit_feedback', methods=['POST'])
def submit_feedback():
    rating = request.form.get('rating')
    comment = request.form.get('comment')
    username = session.get('username') if 'user_id' in session else "Guest User"
    conn = get_db_connection()
    conn.execute('INSERT INTO feedback (username, rating, comment) VALUES (?, ?, ?)', (username, rating, comment))
    conn.commit()
    conn.close()
    return redirect(url_for('dashboard'))

@app.route('/admin')
def admin_panel():
    if session.get('role') != 'admin': return "Access Denied"
    conn = get_db_connection()
    users = conn.execute('SELECT * FROM users').fetchall()
    feedback = conn.execute('SELECT * FROM feedback ORDER BY date DESC').fetchall()
    total_uploads = conn.execute('SELECT COUNT(*) FROM user_files').fetchone()[0]
    last_upload_row = conn.execute('SELECT created_at FROM user_files ORDER BY created_at DESC LIMIT 1').fetchone()
    last_upload = last_upload_row[0] if last_upload_row else "N/A"
    conn.close()
    return render_template('admin.html', users=users, feedback=feedback, total_uploads=total_uploads, last_upload=last_upload)

@app.route('/delete_user/<int:uid>')
def delete_user(uid):
    if session.get('role') == 'admin':
        c = get_db_connection(); c.execute('DELETE FROM users WHERE user_id=?', (uid,)); c.commit(); c.close()
    return redirect(url_for('admin_panel'))

@app.route('/toggle_block/<int:uid>')
def toggle_block(uid):
    if session.get('role') == 'admin':
        conn = get_db_connection()
        curr_status = conn.execute('SELECT is_blocked FROM users WHERE user_id=?', (uid,)).fetchone()[0]
        conn.execute('UPDATE users SET is_blocked=? WHERE user_id=?', (0 if curr_status else 1, uid)); conn.commit(); conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/wipe_data')
def wipe_data():
    if session.get('role') != 'admin': return "Access Denied"
    conn = get_db_connection()
    conn.execute('DELETE FROM user_files'); conn.execute('DELETE FROM feedback'); conn.execute('DELETE FROM users WHERE role != "admin"'); conn.commit(); conn.close()
    for f in os.listdir(app.config['UPLOAD_FOLDER']):
        try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], f))
        except: pass
    return redirect(url_for('admin_panel'))

@app.route('/wipe_feedbacks')
def wipe_feedbacks():
    if session.get('role') == 'admin':
        conn = get_db_connection(); conn.execute('DELETE FROM feedback'); conn.commit(); conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/delete_feedback/<int:id>')
def delete_feedback(id):
    if session.get('role') == 'admin':
        conn = get_db_connection(); conn.execute('DELETE FROM feedback WHERE id=?', (id,)); conn.commit(); conn.close()
    return redirect(url_for('admin_panel'))

if __name__ == '__main__':
    print("--- SERVER IS LIVE ---")
    app.run(debug=True, threaded=False, use_reloader=False)