# v0.2.0 · 光譜處理與製圖操作改善

## 如何更新

- **v0.1.1**　儲存專案，關閉其他 RamanStudio 視窗，點「設定 → 立即檢查更新」。看到 v0.2.0 後按「是」，等程式重新啟動。
- **第一次使用或仍在 v0.1.0**　下載 [Windows 64 位元 ZIP](https://github.com/njj7899/RamanStudio/releases/download/v0.2.0/RamanStudio-v0.2.0-Windows-x64.zip)，全部解壓縮到新資料夾，再開啟 RamanStudio.exe。請保留整個資料夾。

## 這次改了什麼

- **基線和平滑**　拖動滑桿先看一筆的變化，放開套用到選定樣品，拖動中按 Esc 可取消。仍可直接輸入精確數值。
- **處理預設**　從「管理預設」編輯、複製、刪除或匯入匯出。要直接沿用某筆的處理條件，右鍵點樣品或最新結果即可選擇套用對象。
- **切割、歸一化和尋峰**　圖上預覽切割區間、查看歸一化基準點。尋峰時可調整高度門檻、限定區間並查看候選數。
- **製圖**　右鍵點圖例可逐格調整位置與欄數，預覽會提示可能遮線或超出圖框的位置。

## 修正

- 全隱藏後只勾選一條光譜就能立即顯示。
- 捲動設定面板時，滾輪不再改動下拉選項、數字欄或滑桿。
- 混合不同平滑點數的樣品時，未編輯就離開欄位會保留各筆原值。

本次沿用原有光譜處理演算法。啟動時檢查更新仍預設關閉。

# v0.1.1 · Windows updates

Manual checks show the installed version. Confirm a newer release to download, verify, install and restart. Startup checks remain opt-in. Upgrade from v0.1.0 by extracting a fresh download once.

# v0.1.0 · Public beta

First public-series test candidate following internal Studio 6. Local presets, corrected shifted normalization validation, two-curve intensity measurements, release checks and ZIP verification.