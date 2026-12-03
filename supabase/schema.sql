-- 1. Yatirim portfoyu tablosu
create table if not exists public.yatirim_portfoyleri (
  user_id uuid primary key references auth.users(id) on delete cascade,
  data jsonb not null,
  updated_at timestamptz default now()
);

-- 2. Kullanici basi 250 KB veri siniri
alter table public.yatirim_portfoyleri
  drop constraint if exists max_yatirim_size;
alter table public.yatirim_portfoyleri
  add constraint max_yatirim_size
  check (pg_column_size(data) <= 262144);

-- 3. Row Level Security (RLS)
alter table public.yatirim_portfoyleri enable row level security;

drop policy if exists "Kullanici kendi yatirim verisini yonetir" on public.yatirim_portfoyleri;
create policy "Kullanici kendi yatirim verisini yonetir"
  on public.yatirim_portfoyleri for all
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- 4. Davet kodlari tablosu
create table if not exists public.davet_kodlari (
  kod text primary key,
  aktif boolean not null default true,
  kullanim_sayisi int not null default 0,
  max_kullanim int not null default 50
);

alter table public.davet_kodlari enable row level security;

insert into public.davet_kodlari (kod, aktif, max_kullanim)
values ('YATIRIM2026', true, 50)
on conflict (kod) do nothing;

-- 5. Kayit aninda davet kodu dogrulama tetikleyicisi
create or replace function public.davet_kodu_kontrol()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  girilen_kod text;
begin
  girilen_kod := upper(trim(coalesce(new.raw_user_meta_data->>'invite_code', '')));

  if girilen_kod = '' then
    raise exception 'Kayit icin davet kodu gereklidir.';
  end if;

  update public.davet_kodlari
  set kullanim_sayisi = kullanim_sayisi + 1
  where kod = girilen_kod
    and aktif = true
    and kullanim_sayisi < max_kullanim;

  if not found then
    raise exception 'Gecersiz veya kullanim limiti dolmus davet kodu.';
  end if;

  return new;
end;
$$;

drop trigger if exists trg_davet_kodu_kontrol on auth.users;
create trigger trg_davet_kodu_kontrol
  before insert on auth.users
  for each row execute function public.davet_kodu_kontrol();