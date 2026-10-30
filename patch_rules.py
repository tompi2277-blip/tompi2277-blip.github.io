import sys
sys.stdout.reconfigure(encoding='utf-8')

path = r'C:\Users\shrop\ai_work\ai_autoagent\skills\核心規範\核心規則.md'

with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. 在「多技能注入時重複搜尋」後面加上 Markdown 表格規則
old_rule = '🔴 多技能注入時重複搜尋'
new_rule = ('🔴 多技能注入時重複搜尋\n'
            '🔴 **Markdown 表格格式錯誤**（`| --- |` 分隔線只能出現在標題列正下方一次，'
            '禁止在資料行之間插入額外的分隔行，違者導致格線跑掉）')

if old_rule in text:
    text = text.replace(old_rule, new_rule, 1)
    print('✅ Step 1: 紅線規則已新增')
else:
    print('❌ Step 1: 找不到插入點')

# 2. 版本號 v6.8 → v6.9
text = text.replace('name: 核心規則 v6.8 (精簡版)', 'name: 核心規則 v6.9 (精簡版)')
text = text.replace('**版本號**：v6.8', '**版本號**：v6.9')

# 3. changelog 加一筆
old_log = "- 'v6.8: 新增「📅 資料日期強制驗證」紅線規則 + 檢查清單第 7 項，防止使用過月舊資料'"
new_log = (old_log + '\n'
           "- 'v6.9: 新增 Markdown 表格格式紅線規則，禁止在資料行之間插入額外分隔行，防止格線跑掉'")
if old_log in text:
    text = text.replace(old_log, new_log, 1)
    print('✅ Step 2: changelog 已更新')
else:
    print('❌ Step 2: changelog 找不到')

with open(path, 'w', encoding='utf-8') as f:
    f.write(text)

print('✅ 核心規則.md 已儲存')
