from collections import defaultdict
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from open_webui.models.credits import CreditLogSimpleModel, CreditLogs
from open_webui.models.models import Models, ModelPriceForm
from open_webui.models.users import UserModel, Users
from open_webui.utils.auth import get_verified_user, get_admin_user
from open_webui.utils.models import get_all_models

router = APIRouter()

PAGE_ITEM_COUNT = 30


@router.get('/logs', response_model=list[CreditLogSimpleModel])
async def list_credit_logs(
	page: Optional[int] = None, user: UserModel = Depends(get_verified_user)
) -> list[CreditLogSimpleModel]:
	if page:
		limit = PAGE_ITEM_COUNT
		offset = (page - 1) * limit
		return CreditLogs.get_credit_log_by_page(user_ids=[user.id], offset=offset, limit=limit)

	return CreditLogs.get_credit_log_by_page(user_ids=[user.id], offset=0, limit=10)


class DeleteLogsForm(BaseModel):
	timestamp: int = Field(gt=0)


class DeleteLogsResponse(BaseModel):
	affect_rows: int


@router.delete('/logs')
async def delete_credit_logs(
	form_data: DeleteLogsForm, _: UserModel = Depends(get_admin_user)
) -> DeleteLogsResponse:
	return DeleteLogsResponse(
		affect_rows=CreditLogs.delete_log_by_timestamp(form_data.timestamp)
	)


@router.get('/all_logs')
async def get_all_logs(
	query: Optional[str] = None,
	page: Optional[int] = None,
	limit: Optional[int] = None,
	_: UserModel = Depends(get_admin_user),
):
	page = page or 1
	limit = limit or PAGE_ITEM_COUNT
	offset = (page - 1) * limit

	users = Users.get_users(filter={'query': query})
	user_map = {user.id: user.name for user in users['users']}
	if query and not user_map:
		return {'total': 0, 'results': []}

	user_ids = list(user_map.keys()) if query else None
	results = CreditLogs.get_credit_log_by_page(user_ids=user_ids, offset=offset, limit=limit)
	total = CreditLogs.count_credit_log(user_ids=user_ids)

	for result in results:
		setattr(result, 'username', user_map.get(result.user_id, ''))

	return {'total': total, 'results': results}


@router.get('/models/price')
async def get_model_price(request: Request, user: UserModel = Depends(get_admin_user)):
	return {
		model['id']: model.get('info', {}).get('price') or {}
		for model in await get_all_models(request, user)
		if model.get('info') and not model.get('info', {}).get('base_model_id')
	}


@router.put('/models/price')
async def update_model_price(
	form_data: dict[str, dict], _: UserModel = Depends(get_admin_user)
):
	for model_id, price in form_data.items():
		model = Models.get_model_by_id(id=model_id)
		if not model:
			continue
		model.price = ModelPriceForm.model_validate(price).model_dump() if price else None
		Models.update_model_by_id(id=model_id, model=model)
	return f'success update price for {len(form_data)} models'


class StatisticRequest(BaseModel):
	start_time: int
	end_time: int
	query: Optional[str] = None


@router.post('/statistics')
async def get_statistics(
	form_data: StatisticRequest, _: UserModel = Depends(get_admin_user)
):
	user_ids = []
	if form_data.query:
		users = Users.get_users(filter={'query': form_data.query})['users']
		user_map = {user.id: user.name for user in users}
		user_ids = list(user_map.keys())
		if not user_ids:
			return {
				'total_tokens': 0,
				'total_credit': 0,
				'model_cost_pie': [],
				'model_token_pie': [],
				'user_cost_pie': [],
				'user_token_pie': []
			}
	else:
		users = Users.get_users()['users']
		user_map = {user.id: user.name for user in users}

	logs = CreditLogs.get_log_by_time(form_data.start_time, form_data.end_time, user_ids)

	total_tokens = 0
	total_credit = 0
	model_cost_pie = defaultdict(int)
	model_token_pie = defaultdict(int)
	user_cost_pie = defaultdict(int)
	user_token_pie = defaultdict(int)

	for log in logs:
		if not log.detail.usage or log.detail.usage.total_price is None:
			continue

		model = log.detail.api_params.model
		if not model:
			continue

		total_tokens += log.detail.usage.total_tokens
		total_credit += log.detail.usage.total_price

		model_key = log.detail.api_params.model.id
		model_cost_pie[model_key] += log.detail.usage.total_price
		model_token_pie[model_key] += log.detail.usage.total_tokens

		user_key = f"{log.user_id}:{user_map.get(log.user_id, log.user_id)}"
		user_cost_pie[user_key] += log.detail.usage.total_price
		user_token_pie[user_key] += log.detail.usage.total_tokens

	return {
		'total_tokens': total_tokens,
		'total_credit': total_credit,
		'model_cost_pie': [
			{'name': model, 'value': total} for model, total in model_cost_pie.items()
		],
		'model_token_pie': [
			{'name': model, 'value': total} for model, total in model_token_pie.items()
		],
		'user_cost_pie': [
			{'name': user.split(':', 1)[1], 'value': total}
			for user, total in user_cost_pie.items()
		],
		'user_token_pie': [
			{'name': user.split(':', 1)[1], 'value': total}
			for user, total in user_token_pie.items()
		]
	}
