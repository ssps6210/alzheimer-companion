"""阿公的小幫手：companion_web.py 背後的程式。

  config   .env、conf.yaml、語言包（lang/）——其他模組都從這裡讀設定
  guards   確定性的照護護欄（死訊、出門、錢、緊急詞），不靠模型
  family   家庭事實表 family.yaml
  llm      大腦：本機優先、雲端備援，組系統提示詞
  memory   近期對話、長期摘要、「最近常說的話」
  notify   Telegram／LINE 通知、每日摘要
  phrases  家人親口錄的固定句
  voice    呼叫聲音服務（voice_server.py），失敗退回通用聲；設定與撤回克隆聲音
  app      網頁伺服器與路由；pages/ 是長輩畫面和家人管理台
"""
