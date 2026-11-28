# Kadr

Lokalny edytor pionowych klipów na TikToka, YouTube Shorts i Instagram Reels (Windows).

## Instalacja

W PowerShell:

    irm https://raw.githubusercontent.com/hubert372/kadr/main/install.ps1 | iex

Instalator pobiera Git, Pythona i FFmpeg (jeśli ich brakuje), instaluje zależności i tworzy skrót „Kadr” na pulpicie.

## Co potrafi

- pobiera cały film z linku (yt-dlp) albo wczytuje plik z dysku,
- przycinanie na osi czasu, gotowe długości 15 / 30 / 45 / 60 s,
- kadr 9:16 (1080 × 1920): rozmyte tło, przycięcie albo kamerka u góry i gra na dole,
- napisy z rozpoznawania mowy (faster-whisper) z poprawianiem tekstu, 6 stylów,
- tytuł na filmie, 5 stylów,
- nakładka PNG na cały klip, muzyka z pliku, głośności, płynne wejście i wyjście,
- szablony wyglądu, dokładny podgląd klatki, strefy bezpieczne TikToka,
- wszystko zapisuje się samo; aktualizacja przy starcie i przyciskiem „Sprawdź aktualizacje”.

Pobieraj i publikuj tylko materiały, do których masz prawa albo zgodę autora.

Dane (projekty, pobrane filmy) są w folderze `data/`, gotowe klipy w `out/`.

Czcionki w `fonts/` są na licencji SIL Open Font License (Anton, Poppins, Bebas Neue, Bangers).
